"""Ask questions. `/query` runs the agent, as one JSON response or as a live
stream of steps and drafts (`api/streaming.py`); `/compare` is a convenience
that phrases a side-by-side comparison. All are scoped to the current user and
metered against their limits."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request
from prometheus_client import Counter
from sqlalchemy import select
from sse_starlette.sse import EventSourceResponse

from graphrag.agent.prompts import CLOSED_DOMAIN_REFUSAL
from graphrag.agent.review.citations import (
    CitationReport,
    available_sources,
    order_by_citation,
    source_key,
    verify_citations,
)
from graphrag.api.deps import AuthUser, get_container, get_db, get_query_service
from graphrag.api.schemas import (
    CompareRequest,
    QueryRequest,
    QueryResponse,
    SafetyInfo,
    Source,
    ToolCall,
)
from graphrag.api.streaming import LiveFinal, sse_live
from graphrag.container import Container
from graphrag.core.logging import get_logger
from graphrag.db.engine import session_scope
from graphrag.db.models import Message, Thread
from graphrag.limits import enforce_message_limits
from graphrag.llm.registry import resolve_model
from graphrag.pipelines import QueryService
from graphrag.retrieval.overview import about_the_shelf
from graphrag.retrieval.reranker import CALIBRATED
from graphrag.shelves import shelf_by_id, shelf_for_request
from graphrag.trace import Tracer, step
from graphrag.trace import steps as trace_steps
from graphrag.usage import TokenMeter, estimate_tokens, record_answer_tokens

router = APIRouter(tags=["query"])
log = get_logger(__name__)

# Bound what the output guard sees: the groundedness check only needs the
# retrieved evidence, and forwarding the whole corpus would be slow and could
# trip the guard's own input-size caps.
_MAX_GUARD_DOCS = 8
_MAX_DOC_CHARS = 4000

_REFUSAL = "I can't help with that request."


# Of the eight, how many the graph tools' text may take. They come first: an
# answer built from community summaries ("what are these files about?") has
# nothing else to be judged against. Before, only chunks were sent, so the
# judge called a correct overview "ungrounded" (1.00) and the guard withheld
# it. The rest stay for chunks, which carry most answers.
_MAX_GRAPH_DOCS = 3


def _context_docs(sources, graph=()) -> list[dict[str, str]]:
    """What the answer was built from, in the guard's `context_docs` shape
    (enables the output-direction groundedness / hallucination check): the text
    the graph tools returned, then the retrieved chunks."""
    docs: list[dict[str, str]] = []
    for g in graph:
        text = g.get("text", "")
        # A global_search result runs to twice the per-doc cap: split it
        # rather than cut the communities at the end off.
        for start in range(0, len(text), _MAX_DOC_CHARS):
            if len(docs) >= _MAX_GRAPH_DOCS:
                break
            docs.append({
                "id": f"{g.get('source', 'graph')}#{len(docs) + 1}",
                "text": text[start : start + _MAX_DOC_CHARS],
                "source": g.get("source", "graph"),
            })
    room = _MAX_GUARD_DOCS - len(docs)
    docs += [
        {"id": c.chunk_id, "text": c.text[:_MAX_DOC_CHARS], "source": c.source}
        for c in sources[:room]
    ]
    return docs


def _safety_info(verdict, stage: str) -> SafetyInfo | None:
    """Surface a block/flag/redaction to the client; None when the guard allowed."""
    if verdict.blocked:
        action = "block"
    elif verdict.modified:
        action = "redacted"
    elif verdict.flagged:
        action = "flag"
    else:
        return None
    return SafetyInfo(action=action, stage=stage, reasons=list(verdict.reasons))


def _response(
    answer: str,
    sources,
    tool_calls,
    safety: SafetyInfo | None = None,
    cited: frozenset[str] = frozenset(),
) -> QueryResponse:
    return QueryResponse(
        answer=answer,
        sources=[
            Source.from_chunk(c, cited=source_key(c.source) in cited) for c in sources
        ],
        tool_calls=[ToolCall(**tc) for tc in tool_calls],
        safety=safety,
    )


def _review_citations(answer: str, result) -> tuple[list, CitationReport]:
    """Check a finished answer's citations. No model call — a regex and two set
    operations, so this runs on every answer.

    It makes two corrections to what the agent handed back:

    - **A refusal keeps no sources.** The model refuses precisely when nothing
      retrieved covers the question, so returning the chunks it rejected invites
      the reader to believe the answer came from them. Until now a model-emitted
      refusal shipped with a full `sources` array.
    - **Cited sources sort first** and are marked, so a client can separate the
      evidence the answer used from what retrieval merely surfaced.
    """
    with step(
        trace_steps.CHECK_CITATIONS,
        answer=answer,
        retrieved=len(result.sources),
        labels=list(result.source_labels),
    ) as s:
        report = verify_citations(
            answer, available_sources(result.sources, result.source_labels)
        )
        s.output(
            cited=sorted(report.cited),
            fabricated=sorted(report.fabricated),
            refusal=report.refusal,
            available=sorted(report.available),
        )
    if report.refusal:
        return [], report
    if report.fabricated:
        # Advisory for now: the answer still ships. Repairing it is the review
        # loop's job, and blocking on a regex would turn a working answer into
        # a refusal the moment a source name confuses the parser.
        log.warning(
            "citations_fabricated",
            cited=sorted(report.fabricated),
            available=len(report.available),
        )
    return order_by_citation(result.sources, report), report


# How often the closed-domain gate actually decides. `bypassed` is the one to
# watch: every failover past the calibrated reranker (a rate-limited Cohere key
# is enough) suspends the gate, and nothing user-visible says so — off-topic
# questions simply start reaching the agent.
_GATE = Counter(
    "graphrag_relevance_gate_total",
    "Closed-domain gate outcomes",
    ["outcome"],  # passed | refused | bypassed | empty | overview
)


def _gate_applies(probe) -> bool:
    """May `retrieval.min_relevance` be compared against these scores?

    The threshold is calibrated on the reranker's relevance scale. When every
    reranker in the chain is down the scores are raw retrieval similarities on
    a different scale entirely, and comparing them would refuse whole
    conversations — or admit everything — for a reason no log would explain.
    So a degraded reranker suspends the gate: answering with citations from the
    best available chunks is the better failure, and the retrieval itself is
    unaffected.
    """
    if probe[0].metadata.get(CALIBRATED, True):
        return True
    log.warning("relevance_gate_bypassed", reason="reranker degraded")
    return False


async def _probe(
    service: QueryService, question: str, tenant: str, meter: TokenMeter,
    shelf: str | None = None,
):
    """The closed-domain gate's retrieval, off the event loop.

    `service.search` is fully synchronous — an embedding round trip, three Neo4j
    queries and a rerank — and the API runs a single uvicorn worker (the DuckDB
    provider requires it). Calling it inline froze the whole process for the
    duration, including token flushes for other users' in-flight streams.

    `asyncio.to_thread` copies the caller's context, so the meter bound around
    this call is still visible inside the retriever's own thread pools.
    """
    return await asyncio.to_thread(
        service.search, question, user_id=tenant, meter=meter, shelf=shelf
    )


def _pick_model(request: Request, container: Container, requested: str | None):
    """Resolve a requested model id against both allowlists, or None for the
    default.

    Two lists, and the second was previously read by nobody: `llm.allowed` in
    the profile, then whatever an admin narrowed it to in the console. Storing
    that narrowing without enforcing it meant "disable a model" removed it from
    the picker and left it fully callable over the API.
    """
    if not requested:
        return None
    return resolve_model(
        requested, container.settings, getattr(request.app.state, "enabled_models", None)
    )


def _chat_model(request: Request, container: Container, requested: str | None):
    """A provider client for a validated (provider, model), or None for the
    default. A raw request string never reaches a provider client."""
    chosen = _pick_model(request, container, requested)
    return container.chat_model(chosen.provider, chosen.model) if chosen else None


async def _book(
    request: Request, container: Container, user: AuthUser, meter: TokenMeter, meta: dict
) -> None:
    """Charge whatever this request has spent so far to the caller."""
    tokens_in, tokens_out = meter.totals
    await record_answer_tokens(
        getattr(request.app.state, "usage", None), container.redis,
        tenant_id=user.tenant_id, account_id=user.user_id,
        tokens=tokens_out, input_tokens=tokens_in, meta=meta,
    )


async def _owned_thread(
    db, user: AuthUser, thread_id: str
) -> tuple[str | None, uuid.UUID | None]:
    """Confirm the caller owns this conversation; return its id and its shelf.

    Returns `(None, None)` when there is nothing to check against (no database,
    or a dev-mode identity), which leaves the old free-form thread ids working.
    """
    if db is None or not thread_id or thread_id == "default":
        return None, None
    try:
        owner = uuid.UUID(str(user.user_id))
        tid = uuid.UUID(thread_id)
    except (ValueError, AttributeError, TypeError):
        return None, None
    async with session_scope(db) as s:
        found = (
            await s.execute(
                select(Thread.id, Thread.shelf_id).where(
                    Thread.id == tid, Thread.user_id == owner, Thread.deleted_at.is_(None)
                )
            )
        ).one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="No such conversation.")
    return str(found[0]), found[1]


async def _shelf_for(
    db, user: AuthUser, req, thread_id: str | None, thread_shelf: uuid.UUID | None
):
    """Which shelf this question searches.

    An existing conversation decides, and the request's `shelf_id` is only read
    when there is no conversation yet. Honouring a stale `shelf_id` — the picker
    moved after the thread started — would search a corpus this thread's history
    was never grounded in, while the agent's memory (keyed on the *thread's*
    corpus) stayed where it was: the answer would cite documents the transcript
    above it has never mentioned.

    The branch is on `thread_id`, not on `thread_shelf`. A thread pinned to the
    default shelf has `shelf_id IS NULL` — as does every thread predating
    shelves — so branching on the shelf would hand exactly those conversations
    back to whatever the request asked for, which is the case this exists to
    prevent. NULL means "the default shelf", not "no opinion".
    """
    if thread_id is not None:
        return await shelf_by_id(db, _owner_uuid(user), thread_shelf)
    return await shelf_for_request(db, user, req.shelf_id)


def _owner_uuid(user: AuthUser) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(user.user_id))
    except (ValueError, AttributeError, TypeError):
        return None


async def _save_turn(
    db, thread_id: str | None, question: str, answer: str, sources, model: str
) -> None:
    """Persist one exchange. Never raises: the answer already reached the user,
    and losing a transcript row must not turn a served request into an error."""
    if db is None or not thread_id:
        return
    from graphrag.core.logging import get_logger

    try:
        async with session_scope(db) as s:
            s.add(Message(thread_id=uuid.UUID(thread_id), role="user", content=question))
            s.add(
                Message(
                    thread_id=uuid.UUID(thread_id),
                    role="assistant",
                    content=answer,
                    sources=[Source.from_chunk(c).model_dump() for c in sources],
                    model=model or None,
                )
            )
            thread = (
                await s.execute(select(Thread).where(Thread.id == uuid.UUID(thread_id)))
            ).scalar_one_or_none()
            if thread is not None and thread.title == "New chat":
                # Name the conversation after its opening question, so the
                # sidebar is scannable without the user renaming anything.
                thread.title = question.strip()[:60] or "New chat"
    except Exception as exc:
        get_logger(__name__).warning("transcript_save_failed", error=str(exc))


async def _guard_input(guard, question: str):
    """The input guard, traced. Returns the verdict."""
    with step(trace_steps.GUARD_INPUT, question=question) as s:
        if not guard.enabled:
            s.skip("safety.enabled is false")
            return None
        verdict = await guard.check_input(question)
        s.output(
            action=verdict.action,
            blocked=verdict.blocked,
            flagged=verdict.flagged,
            reasons=list(verdict.reasons),
        )
        return verdict


async def _guard_output(guard, question: str, answer: str, sources, graph=()):
    """The output guard, traced. Returns the verdict, or None when off."""
    docs = _context_docs(sources, graph)
    with step(trace_steps.GUARD_OUTPUT, answer=answer, docs=len(docs)) as s:
        if not guard.enabled:
            s.skip("safety.enabled is false")
            return None
        verdict = await guard.check_output(question, answer, docs=docs)
        s.output(
            action=verdict.action,
            blocked=verdict.blocked,
            flagged=verdict.flagged,
            modified=verdict.modified,
            reasons=list(verdict.reasons),
        )
        return verdict


async def _gate(service, question, container, tenant, meter, shelf):
    """The closed-domain gate, traced. Returns True when the question passes.

    The step records the score the decision turned on and the threshold it was
    compared against, because "refused as off-topic" is the outcome a reader is
    most likely to dispute.

    A question about the shelf as a whole ("what are these files about?")
    passes whatever its score: no single passage answers it, so the reranker
    scores every one near zero, yet it is in scope by definition. It still
    needs a non-empty probe — an empty shelf has nothing to give an overview
    of. See `retrieval/overview.py`.
    """
    min_rel = container.settings.retrieval.min_relevance
    with step(trace_steps.GATE_PROBE, question=question, min_relevance=min_rel) as s:
        if min_rel <= 0:
            s.skip("retrieval.min_relevance is 0, so the gate is disabled")
            return True
        probe = await _probe(service, question, tenant, meter, shelf)
        applies = bool(probe) and _gate_applies(probe)
        below = applies and probe[0].score < min_rel
        overview = bool(probe) and below and about_the_shelf(question)
        passed = bool(probe) and (not below or overview)
        _GATE.labels(
            outcome="empty" if not probe else
            "bypassed" if not applies else
            "overview" if overview else
            "passed" if passed else "refused"
        ).inc()
        s.output(
            candidates=len(probe),
            top_score=round(probe[0].score, 4) if probe else None,
            calibrated=applies,
            passed=passed,
            overview=overview,
            top=[
                {"source": c.source, "score": round(c.score, 4)} for c in probe[:5]
            ],
        )
        return passed


def _bill_step(meter, **meta) -> None:
    """Record what the run cost. A step rather than a log line because the
    inspector's whole point is that the expensive stages are visible."""
    tokens_in, tokens_out = meter.totals
    with step(trace_steps.BILLING, **meta) as s:
        s.output(
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            model_calls=getattr(meter, "calls", 0),
            provider_reported=getattr(meter, "reported", False),
        )


@dataclass
class Answered:
    """What one question settled on, after every check has had its say."""

    answer: str
    sources: list
    tool_calls: list
    safety: SafetyInfo | None = None
    cited: frozenset[str] = frozenset()
    # ok | flagged | refused | off_topic | blocked | redacted
    outcome: str = "ok"

    def source_payload(self) -> list[dict]:
        return [
            Source.from_chunk(c, cited=source_key(c.source) in self.cited).model_dump()
            for c in self.sources
        ]


async def run_question(
    *,
    request: Request,
    container: Container,
    service: QueryService,
    user: AuthUser,
    question: str,
    style: str,
    preset: str,
    shelf: str,
    thread_id: str,
    model=None,
    model_name: str = "",
    meta: dict | None = None,
) -> Answered:
    """One question through the whole pipeline: input guard, relevance gate,
    the agent (or the review loop), citation review, output guard, billing.

    The single definition every entry point uses — `/query` in both its forms
    and the pipeline inspector. A streamed answer and an unstreamed one make the
    same decisions because they run the same code; only what a reader sees
    *while* it runs differs (see `api/streaming.py`).
    """
    meta = {"style": style, "preset": preset, **(meta or {})}
    # One meter for the whole request. The probe below reranks before the agent
    # runs, and under a generative reranker that is real spend — a meter created
    # later inside `aanswer` would never see it.
    meter = TokenMeter()
    guard = container.guardrails

    # Guardrails input check — before the model runs. A block short-circuits the
    # whole request: no agent, no retrieval, no tokens spent. No-op when
    # safety.enabled is false (guard.check_input returns an `allow`).
    v_in = await _guard_input(guard, question)
    if v_in is not None and v_in.blocked:
        return Answered(
            v_in.refusal_message or _REFUSAL, [], [],
            safety=_safety_info(v_in, "input"), outcome="blocked",
        )

    # Closed-domain gate: only answer when the knowledge base actually covers the
    # question. One probe retrieval; if nothing clears retrieval.min_relevance, we
    # refuse here — an off-topic question gets an honest "not in the KB" instead of
    # a general-knowledge answer. min_relevance = 0 disables the gate.
    if not await _gate(service, question, container, user.tenant_id, meter, shelf):
        # The probe still cost tokens under a generative reranker, and a refused
        # question is exactly when a caller would otherwise retry for free.
        _bill_step(meter, refused="off_topic")
        await _book(request, container, user, meter, {**meta, "refused": "off_topic"})
        return Answered(CLOSED_DOMAIN_REFUSAL, [], [], outcome="off_topic")

    # Async, not sync-in-threadpool: the API's checkpointer is the async saver,
    # which refuses sync `.invoke()`. Reviewed on every path now — a streamed
    # draft that the review loop repairs is simply superseded on screen.
    answer_for = service.areview if service.review_enabled else service.aanswer
    result = await answer_for(
        question, style=style, thread_id=thread_id,
        user_id=user.tenant_id, model=model, meter=meter,
        shelf=shelf, preset=preset,
    )
    answer, sources, tool_calls = result.answer, result.sources, result.tool_calls
    # Read off the run, not the final text: the agent's tool loop resends the
    # whole prompt every turn, so the visible answer is a small fraction of what
    # the question actually cost. Captured before the guard can swap the text —
    # the model has already run, and billing the refusal that replaces a blocked
    # answer would make the most expensive requests the cheapest ones.
    billable_in = result.input_tokens
    billable = result.output_tokens or estimate_tokens(answer)

    # Citation review (deterministic, no tokens): drops the sources behind a
    # refusal and sorts the ones the answer cited to the front.
    sources, citations = _review_citations(answer, result)
    outcome = "refused" if citations.refusal else "ok"

    # Guardrails output check, enforced: block (withhold the answer) or redact
    # (swap in the sanitized, PII-clean text). The verdict rides back so the UI
    # can show why.
    safety = None
    v_out = await _guard_output(guard, question, answer, sources, result.graph_context)
    if v_out is not None:
        if v_out.blocked:
            answer, sources, tool_calls = (v_out.refusal_message or _REFUSAL), [], []
            citations, outcome = None, "blocked"
        elif v_out.modified and v_out.sanitized_output is not None:
            answer, outcome = v_out.sanitized_output, "redacted"
        elif v_out.flagged:
            outcome = "flagged"
        safety = _safety_info(v_out, "output")

    _bill_step(meter, style=style, preset=preset, model=model_name)
    await record_answer_tokens(
        getattr(request.app.state, "usage", None), container.redis,
        tenant_id=user.tenant_id, account_id=user.user_id,
        tokens=billable, input_tokens=billable_in, meta=meta,
    )
    return Answered(
        answer, sources, tool_calls, safety,
        cited=citations.cited if citations else frozenset(), outcome=outcome,
    )


def live_tracer(container: Container, pipeline: str, owner: str) -> Tracer:
    cfg = container.settings.trace
    return Tracer(
        uuid.uuid4().hex[:12],
        pipeline,
        owner=owner,
        include_text=cfg.include_text,
        max_steps=cfg.max_steps,
        max_preview_chars=cfg.max_preview_chars,
    )


@router.post("/query", response_model=QueryResponse | None)
async def query(
    req: QueryRequest,
    request: Request,
    service: QueryService = Depends(get_query_service),
    container: Container = Depends(get_container),
    user: AuthUser = Depends(enforce_message_limits),
    db=Depends(get_db),
):
    thread_id, thread_shelf = await _owned_thread(db, user, req.thread_id)
    shelf = await _shelf_for(db, user, req, thread_id, thread_shelf)
    # The shelf's own preset is the fallback, not an override: the composer
    # seeds itself from it, so a request that names one has had the user change
    # it deliberately for this question.
    preset = req.preset or shelf.preset
    stream = req.stream if req.stream is not None else container.settings.api.stream
    chosen = _pick_model(request, container, req.model)
    model = container.chat_model(chosen.provider, chosen.model) if chosen else None
    model_name = chosen.model if chosen else container.settings.llm.model

    def ask(**meta) -> Awaitable[Answered]:
        return run_question(
            request=request, container=container, service=service, user=user,
            question=req.question, style=req.style, preset=preset, shelf=shelf.slug,
            thread_id=req.thread_id, model=model, model_name=model_name, meta=meta,
        )

    if not stream:
        done = await ask(stream=False)
        await _save_turn(db, thread_id, req.question, done.answer, done.sources, model_name)
        return _response(done.answer, done.sources, done.tool_calls, done.safety, done.cited)

    # Streamed: the same run, with its steps and drafts relayed as they happen
    # and the guarded answer sent last. A tracer is bound when tracing is on, so
    # the chat can light up the pipeline and link the run to the inspector.
    store = getattr(request.app.state, "trace_store", None)
    tracer = None
    if container.settings.trace.enabled and store is not None:
        pipeline = trace_steps.REVIEW if service.review_enabled else trace_steps.QUERY
        tracer = live_tracer(container, pipeline, user.tenant_id)

    async def run() -> LiveFinal:
        done = await ask(stream=True)
        # Only the text that cleared the guard is kept. The drafts the reader
        # watched being written are never stored.
        await _save_turn(db, thread_id, req.question, done.answer, done.sources, model_name)
        return LiveFinal(
            answer=done.answer,
            sources=done.source_payload(),
            safety=done.safety.model_dump() if done.safety else None,
            outcome=done.outcome,
            trace_id=tracer.trace_id if tracer else None,
        )

    def keep_trace(final: LiveFinal | None, failure: BaseException | None) -> None:
        if tracer is None or store is None:
            return
        tracer.finalize(
            status="error" if failure else "ok",
            title=req.question,
            outcome=final.outcome if final else "error",
            model=model_name, shelf=shelf.slug, preset=preset,
        )
        store.save(tracer.to_dict())

    return EventSourceResponse(
        sse_live(run, tracer=tracer, mask=container.guardrails.enabled, on_finish=keep_trace)
    )


@router.post("/compare", response_model=QueryResponse)
async def compare(
    req: CompareRequest,
    request: Request,
    service: QueryService = Depends(get_query_service),
    container: Container = Depends(get_container),
    user: AuthUser = Depends(enforce_message_limits),
    db=Depends(get_db),
):
    subjects = ", ".join(req.subjects)
    aspects = ("along these aspects: " + ", ".join(req.aspects)) if req.aspects else ""
    question = f"Compare {subjects} {aspects}. Present the comparison as a table."

    thread_id, thread_shelf = await _owned_thread(db, user, req.thread_id)
    shelf = await _shelf_for(db, user, req, thread_id, thread_shelf)
    preset = req.preset or shelf.preset
    meter = TokenMeter()
    guard = container.guardrails
    # Screen the composed question: subjects AND aspects are user-supplied,
    # and either one can carry an injection.
    v_in = await _guard_input(guard, question)
    if v_in is not None and v_in.blocked:
        return _response(
            v_in.refusal_message or _REFUSAL, [], [], _safety_info(v_in, "input")
        )

    if not await _gate(
        service, question, container, user.tenant_id, meter, shelf.slug
    ):
        _bill_step(meter, refused="off_topic", endpoint="compare")
        await _book(
            request, container, user, meter,
            {"style": req.style, "preset": preset,
             "endpoint": "compare", "refused": "off_topic"},
        )
        return _response(CLOSED_DOMAIN_REFUSAL, [], [])

    result = await service.aanswer(
        question, style=req.style, thread_id=req.thread_id, user_id=user.tenant_id,
        model=_chat_model(request, container, req.model), meter=meter,
        shelf=shelf.slug, preset=preset,
    )
    answer, sources, tool_calls = result.answer, result.sources, result.tool_calls
    # Before the guard can replace the text; see the note in `query` above.
    billable_in = result.input_tokens
    billable = result.output_tokens or estimate_tokens(answer)

    sources, citations = _review_citations(answer, result)

    safety = None
    v_out = await _guard_output(guard, question, answer, sources, result.graph_context)
    if v_out is not None:
        if v_out.blocked:
            answer, sources, tool_calls = (v_out.refusal_message or _REFUSAL), [], []
            citations = None
        elif v_out.modified and v_out.sanitized_output is not None:
            answer = v_out.sanitized_output
        safety = _safety_info(v_out, "output")

    # /compare never streams, so it was the other half of the unmetered path —
    # and it composes a table over several subjects, making it the *more*
    # expensive of the two per call.
    _bill_step(meter, style=req.style, preset=preset, endpoint="compare")
    await record_answer_tokens(
        getattr(request.app.state, "usage", None), container.redis,
        tenant_id=user.tenant_id, account_id=user.user_id,
        tokens=billable, input_tokens=billable_in,
        meta={"style": req.style, "preset": preset,
              "stream": False, "endpoint": "compare"},
    )
    return _response(
        answer, sources, tool_calls, safety,
        cited=citations.cited if citations else frozenset(),
    )
