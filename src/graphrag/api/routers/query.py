"""Ask questions. `/query` runs the agent, as one JSON response or as a live
stream of steps and drafts (`api/streaming.py`); `/compare` is a convenience
that phrases a side-by-side comparison. All are scoped to the current user and
metered against their limits."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass, field
from dataclasses import replace as _with

from fastapi import APIRouter, Depends, HTTPException, Request
from prometheus_client import Counter
from sqlalchemy import func, select
from sse_starlette.sse import EventSourceResponse

from graphrag.agent.prompts import CLOSED_DOMAIN_REFUSAL, leak_reference
from graphrag.agent.review.citations import (
    CitationReport,
    available_sources,
    order_by_citation,
    source_key,
    strip_fabricated,
    verify_citations,
)
from graphrag.agent.review.repair import repair_ungrounded
from graphrag.agent.router import CHAT, DOCUMENTS, OUT_OF_SCOPE, RouteDecision, route_message
from graphrag.agent.router import fallback as route_fallback
from graphrag.agent.tools import allow_external_tools
from graphrag.api.deps import AuthUser, get_container, get_db, get_query_service
from graphrag.api.live_answers import AlreadyAnswering
from graphrag.api.schemas import (
    CompareRequest,
    QueryRequest,
    QueryResponse,
    SafetyInfo,
    Source,
    ToolCall,
)
from graphrag.api.streaming import LiveFinal, mask_in_flight, sse_live
from graphrag.byok import ActiveKey, ByokProviderError, describe_failure
from graphrag.container import Container
from graphrag.core.logging import get_logger
from graphrag.core.safehttp import BlockedAddressError
from graphrag.db.engine import session_scope
from graphrag.db.models import Message, Thread
from graphrag.exams.jobs import (
    WANTS_HELP,
    WANTS_MARKS,
    WANTS_PAPER,
    WANTS_PROBLEMS,
    job_for,
    read_off,
    run_job,
    worth_remembering,
)
from graphrag.exams.layout import is_practice, outline
from graphrag.exams.layout import title as paper_title
from graphrag.exams.request import ExamJob, Practice
from graphrag.exams.store import last_practice
from graphrag.exams.tool import use_exam_cards
from graphrag.limits import enforce_message_limits
from graphrag.llm.registry import resolve_model
from graphrag.pipelines import QueryService
from graphrag.retrieval.overview import about_the_shelf
from graphrag.retrieval.reranker import CALIBRATED
from graphrag.safety.corpus import shelf_profile
from graphrag.safety.guardrails import GuardVerdict
from graphrag.shelves import shelf_by_id, shelf_for_request, shelf_uses_external_tools
from graphrag.study import study_request
from graphrag.trace import Tracer, step
from graphrag.trace import steps as trace_steps
from graphrag.usage import (
    TokenMeter,
    estimate_tokens,
    record_answer_tokens,
    record_byok_tokens,
)

router = APIRouter(tags=["query"])
log = get_logger(__name__)

# Bound what the output guard sees: the groundedness check only needs the
# evidence behind the answer, and the judge reads no more than its policy's
# budget anyway (`safety.judge_doc_chars` / `judge_total_chars`).
_MAX_GUARD_DOCS = 12

# The reviser that corrects an ungrounded answer has no such limit, and the
# more of the evidence it can see, the less it removes that was true.
_REPAIR_DOC_CHARS = 4000
_REPAIR_TOTAL_CHARS = 24000
_MAX_REPAIR_DOCS = 16

_REFUSAL = "I can't help with that request."


def _context_docs(
    sources, graph=(), cited=frozenset(), *, per_doc: int = 2000, total: int = 8000,
    max_docs: int = _MAX_GUARD_DOCS,
) -> list[dict[str, str]]:
    """What the answer was built from, in the guard's `context_docs` shape
    (enables the output-direction groundedness check), within the judge's
    reading budget.

    The judge reads at most `per_doc` characters of each document and stops at
    `total` (the guard policy's `judge.max_context_doc_chars` and
    `max_total_doc_chars`). Anything past those is cut on the other side
    without a word, so it is cut here instead, deliberately:

    - **Long texts are split at `per_doc`, not truncated.** global_search
      text went out in 4,000-character slices to a judge that reads 2,000 of
      each, so half of every summary was cut before the judge saw it: the
      likely reason an overview of the files ("what are the files talking
      about?") scored 1.00 ungrounded and was withheld, 2026-12-27.
    - **The budget goes to what the answer cites first**, then to what it
      retrieved but did not cite. An answer is judged against its evidence; a
      passage that merely ranked well can wait.
    - **Uncited graph text takes at most half of what is left** before the
      passages get their turn, so a long community summary the answer did not
      use cannot crowd out the chunks it did read. A cited one is the evidence
      (an overview of the files is built from nothing else) and is not capped.
    """
    cited = {source_key(c) for c in cited}

    def pieces(source: str, text: str, ident: str) -> list[dict[str, str]]:
        return [
            {
                "id": ident if n == 1 else f"{ident}#{n}",
                "text": text[start : start + per_doc],
                "source": source,
            }
            for n, start in enumerate(range(0, len(text), per_doc), 1)
        ]

    graph_docs = [
        pieces(str(g.get("source") or "graph"), str(g.get("text")), str(g.get("source") or "graph"))
        for g in graph
        if g.get("text")
    ]
    chunk_docs = [pieces(c.source, c.text, c.chunk_id) for c in sources if c.text]

    def is_cited(group: list[dict[str, str]]) -> bool:
        return source_key(group[0]["source"]) in cited

    first = [p for g in graph_docs + chunk_docs if is_cited(g) for p in g]
    spare_graph = [p for g in graph_docs if not is_cited(g) for p in g]
    spare_chunks = [p for g in chunk_docs if not is_cited(g) for p in g]
    half = max(0, total - sum(len(p["text"]) for p in first)) // 2
    head: list[dict[str, str]] = []
    while spare_graph and sum(len(p["text"]) for p in head) < half:
        head.append(spare_graph.pop(0))

    docs: list[dict[str, str]] = []
    budget = total
    for piece in first + head + spare_chunks + spare_graph:
        if len(docs) >= max_docs or budget <= 0:
            break
        piece = {**piece, "text": piece["text"][:budget]}
        budget -= len(piece["text"])
        docs.append(piece)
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
    ["outcome"],  # passed | refused | bypassed | empty | overview | web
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


@dataclass(frozen=True)
class ChosenModel:
    """The model one question runs on, and who pays for it."""

    model: object = None  # None = the deployment's default model
    name: str = ""
    own_key: ActiveKey | None = None


async def choose_model(
    request: Request, container: Container, user: AuthUser, requested: str | None
) -> ChosenModel:
    """The user's own key when they have one switched on; otherwise the
    requested platform model (checked against both allowlists) or the default.

    An own key wins over a model picked in the UI. Its whole purpose is that
    this user's questions stop drawing on the deployment's budget, and a stale
    picker selection must not undo that one question at a time.
    """
    byok = getattr(request.app.state, "byok", None)
    if byok is not None:
        key = await byok.active(user.user_id)
        if key is not None:
            # Message.model is 64 characters; the label is for people.
            return ChosenModel(byok.chat_model(key), f"{key.model} (your key)"[:64], key)
    chosen = _pick_model(request, container, requested)
    if chosen is None:
        return ChosenModel(None, container.settings.llm.model)
    return ChosenModel(container.chat_model(chosen.provider, chosen.model), chosen.model)


def _provider_failure(exc: BaseException) -> bool:
    """Whether an exception came out of a model provider call, as opposed to
    this service's own code — only the former is the user's provider's fault."""
    import openai

    seen: BaseException | None = exc
    for _ in range(8):
        if seen is None:
            return False
        if isinstance(seen, (openai.OpenAIError, BlockedAddressError)):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


async def _on_own_key(request: Request, user: AuthUser, own_key: ActiveKey | None, work):
    """Run the model work; when it fails on the user's own provider, say so
    in their terms instead of as a server error. Never retried on our models."""
    try:
        return await work
    except Exception as exc:
        if own_key is None or not _provider_failure(exc):
            raise
        message = describe_failure(exc)
        byok = getattr(request.app.state, "byok", None)
        if byok is not None:
            await byok.note_outcome(user.user_id, message)
        log.info("byok_answer_failed", provider=own_key.provider, reason=message)
        raise ByokProviderError(message) from exc


async def _book_own_key(
    request: Request, user: AuthUser, own_key: ActiveKey, meter: TokenMeter,
    answer: str, meta: dict,
) -> None:
    """Record what the user's own key spent — for their eyes, not the quota."""
    tokens_in, tokens_out = meter.byok_totals
    await record_byok_tokens(
        getattr(request.app.state, "usage", None),
        account_id=user.user_id,
        tokens=tokens_out or estimate_tokens(answer),
        input_tokens=tokens_in,
        meta={**meta, "provider": own_key.provider, "model": own_key.model},
    )
    byok = getattr(request.app.state, "byok", None)
    if byok is not None:
        await byok.note_outcome(user.user_id, None)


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


async def _book_stopped(
    request: Request, container: Container, user: AuthUser, meter: TokenMeter, **meta
) -> None:
    """Charge what an answer had spent when it was stopped. The reader has seen
    the draft by then, so a free stop would be a way around the quota."""
    tokens_in, tokens_out = meter.own_totals
    if not (tokens_in or tokens_out):
        return
    await record_answer_tokens(
        getattr(request.app.state, "usage", None), container.redis,
        tenant_id=user.tenant_id, account_id=user.user_id,
        tokens=tokens_out, input_tokens=tokens_in, meta={**meta, "stopped": True},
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


async def _add_question(s, tid: uuid.UUID, question: str) -> None:
    """The question's row, unless the conversation already ends on it: asking
    again after an answer that was cut short must not show it twice."""
    last = (
        await s.execute(
            select(Message).where(Message.thread_id == tid).order_by(Message.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if last is None or last.role != "user" or last.content != question:
        s.add(Message(thread_id=tid, role="user", content=question))
    thread = (await s.execute(select(Thread).where(Thread.id == tid))).scalar_one_or_none()
    if thread is None:
        return
    # To the top of the list, and named after its opening question, so the
    # sidebar is scannable without the user renaming anything.
    thread.updated_at = func.now()
    if thread.title == "New chat":
        thread.title = _opening(question)


def _opening(question: str) -> str:
    """What a conversation is called after the question it opened with."""
    return question.strip()[:60] or "New chat"


async def _add_answer(
    s, tid: uuid.UUID, question: str, answer: str, sources, model: str
) -> None:
    s.add(
        Message(
            thread_id=tid,
            role="assistant",
            content=answer,
            sources=[Source.from_chunk(c).model_dump() for c in sources],
            model=model or None,
        )
    )
    paper = paper_title(answer) if is_practice(answer) else ""
    if not paper:
        return
    thread = (await s.execute(select(Thread).where(Thread.id == tid))).scalar_one_or_none()
    # "Circuits: mock exam" says more in the list than "/mock Dr Haddad, 5
    # questions". A name somebody gave it themselves stays.
    if thread is not None and thread.title == _opening(question):
        thread.title = paper[:120]


async def _save_question(db, thread_id: str | None, question: str) -> None:
    """Keep the question before it is answered.

    An answer that is stopped, or lost to a restart, then leaves its question
    in the conversation to be asked again, and a conversation still being
    answered already has its name in the list. Never raises (see `_save_turn`).
    """
    if db is None or not thread_id:
        return
    try:
        async with session_scope(db) as s:
            await _add_question(s, uuid.UUID(thread_id), question)
    except Exception as exc:
        log.warning("transcript_save_failed", error=str(exc))


async def _save_answer(
    db, thread_id: str | None, question: str, answer: str, sources, model: str
) -> None:
    """Keep the answer to a question `_save_question` kept. Never raises."""
    if db is None or not thread_id:
        return
    try:
        async with session_scope(db) as s:
            await _add_answer(s, uuid.UUID(thread_id), question, answer, sources, model)
    except Exception as exc:
        log.warning("transcript_save_failed", error=str(exc))


async def _save_turn(
    db, thread_id: str | None, question: str, answer: str, sources, model: str
) -> None:
    """Persist one whole exchange. Never raises: the answer already reached the
    user, and losing a transcript row must not turn a served request into an
    error."""
    if db is None or not thread_id:
        return
    try:
        async with session_scope(db) as s:
            tid = uuid.UUID(thread_id)
            await _add_question(s, tid, question)
            await s.flush()  # the question's id must come before its answer's
            await _add_answer(s, tid, question, answer, sources, model)
    except Exception as exc:
        log.warning("transcript_save_failed", error=str(exc))


# How much of the conversation the input guard sees. Matches the guard policy's
# `judge.include_context_turns`; the guard trims to its own setting anyway, so
# sending more would only be payload.
_GUARD_TURNS = 6
_GUARD_TURN_CHARS = 2000


@dataclass(frozen=True)
class GuardContext:
    """What the guard is told besides the text it judges.

    Both halves were missing. The input guard saw each question alone — a
    follow-up ("and the second one?") with nothing to follow, and a jailbreak
    assembled over several turns as a run of harmless pieces. And neither guard
    knew what the user's documents were, so a question about their own security
    course was judged as if it came from nowhere (see `safety.corpus`).
    """

    history: list[dict[str, str]] = field(default_factory=list)
    corpus: dict | None = None


async def _recent_turns(db, thread_id: str | None) -> list[dict[str, str]]:
    """The conversation so far, oldest first, from the stored transcript.

    `thread_id` must already be verified as the caller's (`_owned_thread`).
    Only screened text is in the transcript — what is stored is the answer
    that cleared the output guard — so nothing here is unscreened model output.
    """
    if db is None or not thread_id:
        return []
    try:
        tid = uuid.UUID(thread_id)
        async with session_scope(db) as s:
            rows = (
                await s.execute(
                    select(Message.role, Message.content)
                    .where(Message.thread_id == tid)
                    .order_by(Message.id.desc())
                    .limit(_GUARD_TURNS)
                )
            ).all()
    except Exception as exc:
        # Context for the judge, not a precondition for answering.
        log.warning("guard_history_unavailable", error=str(exc))
        return []
    return [
        {"role": role, "content": (content or "")[:_GUARD_TURN_CHARS]}
        for role, content in reversed(rows)
    ]


async def outside_tools(container: Container, db, user: AuthUser, shelf) -> bool:
    """Whether this question's shelf may use the operator's outside tools
    (graphrag/mcp/client.py): the owner switched it on, and some tool is live.
    Free on a deployment with none configured — no database read."""
    hub = getattr(container, "mcp_hub", None)
    if hub is None or not hub.available:
        return False
    return await shelf_uses_external_tools(db, user, shelf)


async def guard_context(
    container: Container, db, user: AuthUser, shelf, thread_id: str | None
) -> GuardContext:
    """History and shelf profile for the guard and the router — fetched only
    when one of them is on."""
    if not container.guardrails.enabled and not container.settings.router.enabled:
        return GuardContext()
    history, corpus = await asyncio.gather(
        _recent_turns(db, thread_id),
        shelf_profile(container, db, user, shelf),
    )
    return GuardContext(history=history, corpus=corpus)


async def _guard_input(guard, question: str, ctx: GuardContext | None = None):
    """The input guard, traced. Returns the verdict."""
    ctx = ctx or GuardContext()
    with step(
        trace_steps.GUARD_INPUT,
        question=question,
        context_turns=len(ctx.history),
        corpus=bool(ctx.corpus),
    ) as s:
        if not guard.enabled:
            s.skip("safety.enabled is false")
            return None
        verdict = await guard.check_input(
            question, context=ctx.history or None, corpus=ctx.corpus
        )
        s.output(
            action=verdict.action,
            blocked=verdict.blocked,
            flagged=verdict.flagged,
            reasons=list(verdict.reasons),
        )
        return verdict


async def _guard_output(
    guard, question: str, answer: str, sources, graph=(), corpus: dict | None = None,
    cited=frozenset(), cfg=None,
):
    """The output guard, traced. Returns the verdict, or None when off.

    Sends the system prompt for the guard's local leak check — configured on in
    the policy since the start, and dead until now because nothing sent it. What
    goes is `leak_reference()`, not the raw prompt: the raw prompt contains the
    refusal sentence the model is told to repeat, so every correct refusal
    would have been blocked as a leak. The prompt never reaches the judge; the
    guard uses it only for that local comparison.
    """
    budget = {"per_doc": cfg.judge_doc_chars, "total": cfg.judge_total_chars} if cfg else {}
    docs = _context_docs(sources, graph, cited, **budget)
    with step(trace_steps.GUARD_OUTPUT, answer=answer, docs=len(docs)) as s:
        if not guard.enabled:
            s.skip("safety.enabled is false")
            return None
        verdict = await guard.check_output(
            question, answer, docs=docs,
            system_prompt=leak_reference(), corpus=corpus,
        )
        ungraded = not docs and verdict.blocked_only_for("ungrounded")
        if ungraded:
            verdict = _without_grounding(verdict, answer)
        s.output(
            action=verdict.action,
            blocked=verdict.blocked,
            flagged=verdict.flagged,
            modified=verdict.modified,
            reasons=list(verdict.reasons),
            groundedness=verdict.groundedness_score,
            unsupported=list(verdict.unsupported_claims)[:8],
            grounding_ignored=ungraded,
        )
        return verdict


def _without_grounding(verdict: GuardVerdict, answer: str) -> GuardVerdict:
    """A block that rests on groundedness alone, ruled with no evidence.

    Nothing was sent to ground the text against, and the guard's own prompt
    tells its judge to score groundedness 0 then. Its judge does not always
    listen: on 2026-12-27 it scored the router's polite decline of "Who won
    the 2022 World Cup?" as 1.00 ungrounded, and the guard blocked it, because
    its decision reads every judge score. Such a block is a flag. A blocked
    verdict carries no sanitized text, so what is unmistakable on sight (an
    e-mail address, a credential) is masked here instead; harm, a leak or
    personal data scored as such are their own categories and still block.
    """
    masked = mask_in_flight(answer)
    return _with(
        verdict, action="flag", refusal_message=None,
        sanitized_output=masked if masked != answer else None, modified=masked != answer,
    )


async def _route(
    container: Container, question: str, ctx: GuardContext, meter, web: bool = False,
    practice: Practice | None = None,
) -> RouteDecision:
    """The router, traced (`agent/router.py`). Never raises. `web` tells it the
    shelf may search the web, which widens "documents" to the shelf's subject,
    and `practice` are the practice questions of the conversation: without a
    router, what a message wants with them is read off its form."""
    cfg = container.settings.router
    with step(trace_steps.ROUTE, question=question, context_turns=len(ctx.history),
              web=web) as s:
        if not cfg.enabled:
            s.skip("router.enabled is false")
            return _with(route_fallback(question), practice=read_off(question, practice))
        try:
            llm = container.router_llm
        except Exception as exc:  # a misconfigured chain must not fail the question
            log.warning("router_unavailable", error=str(exc)[:200])
            llm = None
        decision = await route_message(
            llm, question, history=ctx.history, profile=ctx.corpus,
            turns=cfg.history_turns, timeout_s=cfg.timeout_s,
            callbacks=[meter] if meter is not None else None, web=web,
            practice=outline(practice.text) if practice else "",
        )
        if decision.decided_by == "fallback":
            decision = _with(decision, practice=read_off(question, practice))
        s.output(
            route=decision.route,
            standalone=decision.standalone,
            overview=decision.overview,
            practice=decision.practice,
            reply=decision.reply,
            decided_by=decision.decided_by,
            error=decision.error,
        )
        return decision


async def _gate(
    service, question, container, tenant, meter, shelf, overview=None,
):
    """The closed-domain gate, traced. Returns True when the question passes.

    The step records the score the decision turned on and the threshold it was
    compared against, because "refused as off-topic" is the outcome a reader is
    most likely to dispute.

    A question about the shelf as a whole ("what are these files about?")
    passes whatever its score: no single passage answers it, so the reranker
    scores every one near zero, yet it is in scope by definition. It still
    needs a non-empty probe — an empty shelf has nothing to give an overview
    of. See `retrieval/overview.py`.

    `overview` is the router's view of the same thing, as an async callable:
    the probe may start before the router has decided, and the verdict is only
    awaited when the score falls short and the phrase test did not settle it.
    """
    min_rel = container.settings.retrieval.min_relevance
    with step(trace_steps.GATE_PROBE, question=question, min_relevance=min_rel) as s:
        if min_rel <= 0:
            s.skip("retrieval.min_relevance is 0, so the gate is disabled")
            return True
        probe = await _probe(service, question, tenant, meter, shelf)
        applies = bool(probe) and _gate_applies(probe)
        below = applies and probe[0].score < min_rel
        overview_ask = bool(probe) and below and about_the_shelf(question)
        if bool(probe) and below and not overview_ask and overview is not None:
            try:
                overview_ask = bool(await overview())
            except Exception as exc:
                log.debug("overview_hint_failed", error=str(exc))
        overview = overview_ask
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


async def _settle(task) -> None:
    """Let a task whose verdict no longer matters finish, so its trace step is
    complete and its spend is on the meter."""
    if task is None:
        return
    try:
        await task
    except Exception as exc:
        log.debug("screen_task_failed", error=str(exc))


async def _screen(
    guard, question: str, guard_ctx: GuardContext, service, container, tenant,
    meter, shelf, external=False, use_router: bool = True,
    practice: Practice | None = None, covered: bool = False,
):
    """The input guard, the router and the relevance gate, side by side.

    The guard judges the question, the router decides what kind of message it
    is, and the gate's probe retrieves for it. One after the other they cost
    their sum, measured at about 1.4 s for the guard and 3.4 s for the probe
    (docs/EVALUATION.md); side by side they cost the longest.

    The probe can only start early when the question stands on its own. In a
    conversation, "and the second one?" probed as typed matches nothing and
    was refused as off-topic, so there it waits for the router's standalone
    rewrite and probes with that.

    The decision order: a guard block outranks everything; then small talk,
    which the router answers itself; then the evidence. The router reads only
    a short profile of the shelf, so its "unrelated" is a suggestion the probe
    checks: run over the eval suite, the router alone declined 11 of 45
    questions the documents answer or name ("When is Lab 4 due?", asked of a
    course whose profile never mentions labs). A request is declined only when
    the router calls it unrelated AND nothing in the documents matches it;
    when the documents do match, it is a document question. A blocked
    question's probe has run for nothing and is booked like any other spend
    (see `run_question`). Nothing that writes an answer reads the question
    before the guard has passed it: the probe only embeds and reranks, and the
    router's reply is discarded on a block.

    `use_router=False` skips the router: `/compare` phrases its own question
    from the subjects it was given, so there is no message to classify.

    Answers to `practice`, the practice questions of this conversation, and
    questions about them skip the gate: no passage matches "1B, 2 True", and
    what they are about was written from the documents. `covered` says the same
    of a command (/mark). A request for a new paper passes like any question
    about the shelf as a whole; whether the documents teach what it should be
    about is judged by the examiner who plans it, from the passages themselves.

    Returns (the input verdict or None, the route decision, whether the gate
    passed, a probe still running): small talk does not wait for the probe it
    needs no answer from. The caller settles it alongside the reply's
    screening, so it is still paid for.
    """
    router = (
        asyncio.ensure_future(
            _route(container, question, guard_ctx, meter, web=external, practice=practice)
        )
        if use_router else None
    )

    def whole_shelf(decision: RouteDecision) -> bool:
        return decision.overview or decision.practice in (WANTS_PAPER, WANTS_PROBLEMS)

    async def overview_hint() -> bool:
        if router is None:
            return False
        return whole_shelf(await asyncio.shield(router))

    gate = None
    if not guard_ctx.history and not covered:
        gate = asyncio.ensure_future(
            _gate(service, question, container, tenant, meter, shelf,
                  overview=overview_hint)
        )
    try:
        v_in = await _guard_input(guard, question, guard_ctx)
    except BaseException:
        if router is not None:
            router.cancel()
        if gate is not None:
            gate.cancel()
        raise
    decision = await router if router is not None else route_fallback(question)
    if v_in is not None and v_in.blocked:
        await _settle(gate)
        return v_in, decision, False, None
    if decision.route == CHAT:
        # Small talk needs no evidence: nothing in the documents answers "hi".
        return v_in, decision, False, gate
    if covered or (practice is not None and decision.practice in (WANTS_MARKS, WANTS_HELP)):
        return v_in, decision, True, gate
    if gate is None:
        # A follow-up: probed only now, with the router's standalone rewrite.
        passed = await _gate(service, decision.standalone or question, container, tenant,
                             meter, shelf, overview=lambda: _ready(whole_shelf(decision)))
    else:
        passed = await gate
    if decision.route == OUT_OF_SCOPE and passed:
        # Judged unrelated from the profile, matched by the documents: they win.
        log.info("route_overruled_by_evidence", standalone=decision.standalone[:120])
        decision = _with(decision, route=DOCUMENTS, reply="", decided_by="evidence")
    elif external and decision.route == DOCUMENTS and not passed:
        # On the shelf's subject but not in its files: with web search on, the
        # agent may look it up, and still says so when it finds nothing. An
        # unrelated request stays declined (above): web search fills gaps in
        # the subject, it does not turn the shelf into an open chatbot.
        _GATE.labels(outcome="web").inc()
        passed = True
    return v_in, decision, passed, None


async def _ready(value):
    return value


def _bill_step(meter, **meta) -> None:
    """Record what the run cost. A step rather than a log line because the
    inspector's whole point is that the expensive stages are visible."""
    tokens_in, tokens_out = meter.totals
    with step(trace_steps.BILLING, **meta) as s:
        out = {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "model_calls": getattr(meter, "calls", 0),
            "provider_reported": getattr(meter, "reported", False),
        }
        if getattr(meter, "byok_calls", 0):
            own_in, own_out = meter.byok_totals
            out.update(own_key_input_tokens=own_in, own_key_output_tokens=own_out)
        s.output(**out)


@dataclass
class Answered:
    """What one question settled on, after every check has had its say."""

    answer: str
    sources: list
    tool_calls: list
    safety: SafetyInfo | None = None
    cited: frozenset[str] = frozenset()
    # ok | flagged | refused | off_topic | blocked | redacted, and
    # chat | declined (the router's own reply) | repaired (corrected to fit
    # the evidence after a groundedness block)
    outcome: str = "ok"
    # The graph facts and community summaries behind `knowledge-graph` style
    # citations ({"source", "text"}): what such a citation points at, for a
    # reader checking the answer (the eval harness's judge does).
    graph_context: list = field(default_factory=list)

    def source_payload(self) -> list[dict]:
        return [
            Source.from_chunk(c, cited=source_key(c.source) in self.cited).model_dump()
            for c in self.sources
        ]


# What the output guard may say about the router's own reply that does not
# apply to it: a decline of an unrelated request is off-topic by definition,
# and a reply that states no facts has nothing to be grounded in.
_NOT_ABOUT_A_REPLY = ("off_topic", "ungrounded")


async def _router_reply(
    request, container: Container, user: AuthUser, guard, question: str,
    decision: RouteDecision, guard_ctx: GuardContext, meter, meta: dict,
    pending=None,
) -> Answered:
    """Ship the router's own reply: small talk, or a kind decline.

    It goes through the output guard like any answer, for personal data,
    secrets, harm and leaks, and it is billed like any request: the router's
    call is on the meter. A speculative probe the reply needed no answer from
    (`pending`) is settled while the guard rules, not before, so "hi" does not
    wait for a search; its spend still lands on this request's bill.
    """
    answer = decision.reply
    outcome = "chat" if decision.route == "chat" else "declined"
    safety = None
    v_out, _ = await asyncio.gather(
        _guard_output(guard, question, answer, [], (), guard_ctx.corpus),
        _settle(pending),
    )
    if v_out is not None:
        if v_out.blocked and not v_out.blocked_only_for(*_NOT_ABOUT_A_REPLY):
            answer, outcome = (v_out.refusal_message or _REFUSAL), "blocked"
            safety = _safety_info(v_out, "output")
        elif v_out.blocked:
            answer = mask_in_flight(answer)  # a block carries no redacted text
        elif v_out.modified and v_out.sanitized_output is not None:
            answer, outcome = v_out.sanitized_output, "redacted"
            safety = _safety_info(v_out, "output")
    _bill_step(meter, route=decision.route)
    await _book(request, container, user, meter, {**meta, "route": decision.route})
    return Answered(answer, [], [], safety, outcome=outcome)


async def _answer_ungrounded(
    container: Container, guard, question: str, answer: str, sources, result,
    citations: CitationReport, verdict, guard_ctx: GuardContext, model, meter,
):
    """An answer the guard blocked for groundedness alone.

    `safety.ungrounded: repair` corrects it against the evidence and screens
    the correction again; `flag` (or a repair that could not be made) keeps
    the original, marked for the reader to check. Either way the text that
    ships has been through the guard's redaction: a blocked verdict carries no
    sanitized text, so the original is screened once more without evidence
    before it is kept.

    Returns (answer, sources, citations or None, outcome, SafetyInfo).
    """
    cfg = container.settings.safety
    reasons = list(verdict.reasons)
    if cfg.ungrounded == "repair":
        docs = _context_docs(
            result.sources, result.graph_context, citations.cited,
            per_doc=_REPAIR_DOC_CHARS, total=_REPAIR_TOTAL_CHARS, max_docs=_MAX_REPAIR_DOCS,
        )
        with step(
            trace_steps.ANSWER_REPAIR,
            answer=answer,
            unsupported=list(verdict.unsupported_claims)[:8],
            docs=len(docs),
        ) as s:
            fixed = await repair_ungrounded(
                model or container.llm, question, answer, docs, verdict.unsupported_claims,
                config={"callbacks": [meter]},
            )
            s.output(answer=fixed, repaired=fixed is not None)
        if fixed is not None:
            available = available_sources(result.sources, result.source_labels)
            report = verify_citations(fixed, available)
            if report.fabricated:
                fixed = strip_fabricated(fixed, report.fabricated)
                report = verify_citations(fixed, available)
            fixed_sources = [] if report.refusal else order_by_citation(result.sources, report)
            # The correction is new text: screened like any answer before it is kept.
            again = await _guard_output(
                guard, question, fixed, fixed_sources, result.graph_context,
                guard_ctx.corpus, cited=report.cited, cfg=cfg,
            )
            if again is None or not again.blocked:
                text = fixed
                if again is not None and again.modified and again.sanitized_output is not None:
                    text = again.sanitized_output
                outcome = "refused" if report.refusal else "repaired"
                info: SafetyInfo | None = SafetyInfo(
                    action="repaired", stage="output", reasons=reasons
                )
                return text, fixed_sources, report, outcome, info
            if not again.blocked_only_for("ungrounded"):
                info = _safety_info(again, "output")
                return (again.refusal_message or _REFUSAL), [], None, "blocked", info
            # Still judged unsupported after the correction: keep it, marked.
            answer, sources, citations, reasons = fixed, fixed_sources, report, list(again.reasons)
    # Keep the answer, marked. Screened once more without evidence, so its PII
    # and secrets are redacted and harm is still judged.
    plain = await _guard_output(guard, question, answer, [], (), guard_ctx.corpus)
    if plain is not None and plain.blocked:
        info = _safety_info(plain, "output")
        return (plain.refusal_message or _REFUSAL), [], None, "blocked", info
    if plain is not None and plain.modified and plain.sanitized_output is not None:
        answer = plain.sanitized_output
    info = SafetyInfo(action="flag", stage="output", reasons=reasons)
    return answer, sources, citations, "flagged", info


# The output guard refuses to read more than 20,000 characters at once (the
# policy's `max_output_chars`) and blocks what is longer. A paper with its
# solutions can be, so it is read in pieces, cut where a question starts.
_PIECE_CHARS = 12_000


def _pieces(answer: str, limit: int = _PIECE_CHARS) -> list[str]:
    """The answer in parts of at most `limit` characters; joined they are it."""
    pieces, current = [], ""
    for part in re.split(r"(?m)^(?=#{2,4} )", answer):
        while len(part) > limit:  # one question longer than a piece: cut at a line
            at = part.rfind("\n", 0, limit) + 1 or limit
            pieces += [current, part[:at]]
            current, part = "", part[at:]
        if len(current) + len(part) > limit:
            pieces.append(current)
            current = ""
        current += part
    return [p for p in [*pieces, current] if p]


async def _screen_work(
    guard, asked: str, answer: str, corpus
) -> tuple[str, str, SafetyInfo | None]:
    """The output guard over exam work: harm, leaks and personal data, in
    pieces. Not groundedness: the numbers of a practice question are new on
    purpose, and a second examiner has checked them (`graphrag.exams.paper`).

    Returns (the text that may ship, the outcome, the guard's note)."""
    verdicts = await asyncio.gather(*(
        _guard_output(guard, asked[:2000], piece, [], (), corpus) for piece in _pieces(answer)
    ))
    kept, outcome, note = [], "ok", None
    for piece, verdict in zip(_pieces(answer), verdicts, strict=True):
        if verdict is None:
            kept.append(piece)
        elif verdict.blocked and not verdict.blocked_only_for(*_NOT_ABOUT_A_REPLY):
            return (verdict.refusal_message or _REFUSAL), "blocked", _safety_info(verdict, "output")
        elif verdict.blocked:
            kept.append(mask_in_flight(piece))  # a block carries no redacted text
        elif verdict.modified and verdict.sanitized_output is not None:
            kept.append(verdict.sanitized_output)
            outcome, note = "redacted", _safety_info(verdict, "output")
        else:
            kept.append(piece)
    return "".join(kept), outcome, note


async def _exam_answer(
    request, container: Container, service: QueryService, user: AuthUser, job: ExamJob, *,
    asked: str, shelf: str, thread_id: str, cards, practice: Practice | None,
    guard_ctx: GuardContext, model, model_name: str, own_key: ActiveKey | None,
    meter: TokenMeter, meta: dict,
) -> Answered:
    """Exam work in place of the agent (`graphrag.exams.jobs`): a new paper,
    marked answers, one question explained. Screened, billed and remembered
    like any answer."""
    result = await _on_own_key(request, user, own_key, run_job(
        job, container=container, service=service, tenant_id=user.tenant_id, shelf=shelf,
        cards=cards, profile=guard_ctx.corpus, practice=practice, history=guard_ctx.history,
        model=model, meter=meter,
    ))
    # Measured before the guard can swap the text, as for any answer.
    billable_in, billable = meter.own_totals if own_key is not None else meter.totals
    answer, outcome, safety = await _screen_work(
        container.guardrails, asked, result.answer, guard_ctx.corpus
    )
    sources = [] if outcome == "blocked" else result.sources
    meta = {**meta, "exam": job.kind}
    _bill_step(meter, exam=job.kind, model=model_name)
    await record_answer_tokens(
        getattr(request.app.state, "usage", None), container.redis,
        tenant_id=user.tenant_id, account_id=user.user_id,
        tokens=billable, input_tokens=billable_in, meta=meta,
    )
    if own_key is not None:
        await _book_own_key(request, user, own_key, meter, result.answer, meta)
    if outcome != "blocked":
        await service.remember(
            asked, worth_remembering(answer), thread_id, user.tenant_id, shelf
        )
    return Answered(
        answer, sources, [], safety,
        cited=frozenset(source_key(c.source) for c in sources), outcome=outcome,
    )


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
    guard_ctx: GuardContext | None = None,
    own_key: ActiveKey | None = None,
    external_tools: bool = False,
    focus: str | None = None,
    exam_cards: list[dict] | None = None,
    meter: TokenMeter | None = None,
    job: ExamJob | None = None,
    practice: Practice | None = None,
) -> Answered:
    """One question through the whole pipeline: input guard, relevance gate,
    the agent (or the review loop), citation review, output guard, billing.

    `focus` is set for a study command (graphrag/study.py): `question` is then
    the instructions the server wrote, and `focus` the short request they came
    from ("Quiz on cells from my documents"), which is what the guard, the
    gate and the output checks read. The router is skipped: a command is a
    request about the documents by construction. `exam_cards` are the shelf's
    past papers, for the exam preset's `exam_papers` tool.

    `job` is set for a command that is exam work (/mock, /solve, /mark), which
    goes round the agent; `practice` are the practice questions this
    conversation already holds. A plain message can turn out to be exam work
    too ("make me an exam on circuits", "1B, 2 True"): see `job_for`.

    The single definition every entry point uses — `/query` in both its forms
    and the pipeline inspector. A streamed answer and an unstreamed one make the
    same decisions because they run the same code; only what a reader sees
    *while* it runs differs (see `api/streaming.py`).
    """
    meta = {"style": style, "preset": preset, **(meta or {})}
    # Only when some outside tool is actually live: an opted-in shelf on a
    # deployment whose servers are down answers as a closed-domain shelf.
    hub = getattr(container, "mcp_hub", None)
    external = external_tools and hub is not None and hub.available
    if external:
        meta["external_tools"] = True
    # One meter for the whole request. The probe below reranks before the agent
    # runs, and under a generative reranker that is real spend — a meter created
    # later inside `aanswer` would never see it. A caller whose run can be
    # stopped brings its own, to book what a stopped run had spent.
    meter = meter if meter is not None else TokenMeter()
    guard = container.guardrails

    # The guardrails input check and the closed-domain gate, side by side (see
    # `_screen`). A block stops the request before any model writes a word. The
    # gate answers only when the knowledge base covers the question: if no
    # passage clears retrieval.min_relevance, an off-topic question gets an
    # honest "not in the KB" instead of a general-knowledge answer.
    # min_relevance = 0 disables the gate; safety.enabled = false the guard.
    guard_ctx = guard_ctx or GuardContext()
    asked = focus or question
    v_in, decision, passed, pending = await _screen(
        guard, asked, guard_ctx, service, container, user.tenant_id, meter,
        shelf, external, use_router=focus is None, practice=practice,
        covered=job is not None and not job.searches_first,
    )
    if v_in is not None and v_in.blocked:
        # The probe ran alongside the guard, so even a block has spend to book.
        _bill_step(meter, refused="blocked")
        await _book(request, container, user, meter, {**meta, "refused": "blocked"})
        return Answered(
            v_in.refusal_message or _REFUSAL, [], [],
            safety=_safety_info(v_in, "input"), outcome="blocked",
        )

    if decision.answered_here:
        # Small talk, or a polite decline of something unrelated to the
        # documents: the router's reply is the answer, and nothing was
        # retrieved for it.
        return await _router_reply(
            request, container, user, guard, asked, decision, guard_ctx, meter, meta,
            pending=pending,
        )

    if not passed:
        # The probe still cost tokens under a generative reranker, and a refused
        # question is exactly when a caller would otherwise retry for free.
        _bill_step(meter, refused="off_topic")
        await _book(request, container, user, meter, {**meta, "refused": "off_topic"})
        return Answered(CLOSED_DOMAIN_REFUSAL, [], [], outcome="off_topic")

    if job is None:
        wants = decision.practice
        if meta.get("command") == "explain":  # "/explain Q3"
            wants = read_off(asked, practice)
        job = job_for(
            wants, decision.topic, asked, decision.standalone, practice,
            past_papers=bool(exam_cards),
        )
    if job is not None:
        await _settle(pending)
        return await _exam_answer(
            request, container, service, user, job, asked=asked, shelf=shelf,
            thread_id=thread_id, cards=exam_cards, practice=practice, guard_ctx=guard_ctx,
            model=model, model_name=model_name, own_key=own_key, meter=meter, meta=meta,
        )

    # Async, not sync-in-threadpool: the API's checkpointer is the async saver,
    # which refuses sync `.invoke()`. Reviewed on every path now — a streamed
    # draft that the review loop repairs is simply superseded on screen.
    if service.review_enabled:
        # On the user's own key the critic and reviser run there too.
        work = service.areview(
            question, style=style, thread_id=thread_id,
            user_id=user.tenant_id, model=model, meter=meter,
            shelf=shelf, preset=preset, review_model=model if own_key else None,
        )
    else:
        work = service.aanswer(
            question, style=style, thread_id=thread_id,
            user_id=user.tenant_id, model=model, meter=meter,
            shelf=shelf, preset=preset,
        )
    with allow_external_tools(external), use_exam_cards(exam_cards):
        result = await _on_own_key(request, user, own_key, work)
    answer, sources, tool_calls = result.answer, result.sources, result.tool_calls
    # Read off the run, not the final text: the agent's tool loop resends the
    # whole prompt every turn, so the visible answer is a small fraction of what
    # the question actually cost. Captured before the guard can swap the text —
    # the model has already run, and billing the refusal that replaces a blocked
    # answer would make the most expensive requests the cheapest ones.
    if own_key is None:
        billable_in = result.input_tokens
        billable = result.output_tokens or estimate_tokens(answer)
    else:
        # Only what ran on the deployment's keys (rerank, mostly) is ours.
        billable_in, billable = meter.own_totals
        own_answer = answer

    # Citation review (deterministic, no tokens): drops the sources behind a
    # refusal and sorts the ones the answer cited to the front.
    citations: CitationReport | None
    sources, citations = _review_citations(answer, result)
    outcome = "refused" if citations.refusal else "ok"

    # Guardrails output check, enforced: block (withhold the answer) or redact
    # (swap in the sanitized, PII-clean text). The verdict rides back so the UI
    # can show why.
    safety = None
    v_out = await _guard_output(
        guard, asked, answer, sources, result.graph_context, guard_ctx.corpus,
        cited=citations.cited, cfg=container.settings.safety,
    )
    if (
        v_out is not None
        and v_out.blocked_only_for("ungrounded")
        and container.settings.safety.ungrounded != "block"
    ):
        # Unsupported, not unsafe: correct it (or keep it, marked) rather than
        # withhold an answer that is usually mostly right. See
        # `agent/review/repair.py`. The correction is billed like the answer.
        spent_in, spent_out = meter.totals
        answer, sources, citations, outcome, safety = await _answer_ungrounded(
            container, guard, asked, answer, sources, result, citations, v_out,
            guard_ctx, model, meter,
        )
        if own_key is None:
            now_in, now_out = meter.totals
            billable_in += max(0, now_in - spent_in)
            billable += max(0, now_out - spent_out)
        if outcome == "blocked":
            tool_calls = []
        v_out = None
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
    if own_key is not None:
        await _book_own_key(request, user, own_key, meter, own_answer, meta)
    return Answered(
        answer, sources, tool_calls, safety,
        cited=citations.cited if citations else frozenset(), outcome=outcome,
        graph_context=[] if outcome == "blocked" else list(result.graph_context or []),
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


async def shelf_exam_cards(db, user: AuthUser, slug: str) -> list[dict]:
    """The shelf's past-paper cards, for the exam preset. [] when none, or
    when they cannot be read (the tool then says there are none)."""
    from graphrag.exams.store import load_cards

    try:
        owner = uuid.UUID(str(user.user_id))
    except (ValueError, TypeError):
        return []
    try:
        return await load_cards(db, owner, slug)
    except Exception as exc:
        log.warning("exam_cards_unavailable", error=str(exc)[:200])
        return []


def _still_answering() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "still_answering",
            "message": "This conversation is still working on your last question. "
                       "Wait for the answer, or stop it first.",
        },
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
    live = request.app.state.live_answers
    if thread_id and live.is_answering(user.user_id, thread_id):
        raise _still_answering()
    shelf = await _shelf_for(db, user, req, thread_id, thread_shelf)
    # The shelf's own preset is the fallback, not an override: the composer
    # seeds itself from it, so a request that names one has had the user change
    # it deliberately for this question.
    preset = req.preset or shelf.preset
    question, focus, shown, job = req.question, None, req.question, None
    if req.command:
        study = study_request(req.command, req.question, req.options, shelf.preset)
        question, focus, shown = study.question, study.focus, study.shown
        preset, job = study.preset, study.job
    cards = await shelf_exam_cards(db, user, shelf.slug) if preset == "exam" else None
    practice = await last_practice(db, thread_id, req.question)
    stream = req.stream if req.stream is not None else container.settings.api.stream
    chosen = await choose_model(request, container, user, req.model)
    model, model_name = chosen.model, chosen.name
    guard_ctx = await guard_context(container, db, user, shelf, thread_id)
    external = await outside_tools(container, db, user, shelf)
    meter = TokenMeter()

    def ask(**meta) -> Awaitable[Answered]:
        if req.command:
            meta["command"] = req.command
        return run_question(
            request=request, container=container, service=service, user=user,
            question=question, style=req.style, preset=preset, shelf=shelf.slug,
            thread_id=req.thread_id, model=model, model_name=model_name, meta=meta,
            guard_ctx=guard_ctx, own_key=chosen.own_key, external_tools=external,
            focus=focus, exam_cards=cards, meter=meter, job=job, practice=practice,
        )

    if not stream:
        done = await ask(stream=False)
        await _save_turn(db, thread_id, shown, done.answer, done.sources, model_name)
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
        await _save_question(db, thread_id, shown)
        try:
            done = await ask(stream=True)
        except asyncio.CancelledError:
            await _book_stopped(request, container, user, meter, preset=preset)
            raise
        # Only the text that cleared the guard is kept. The drafts the reader
        # watched being written are never stored.
        await _save_answer(db, thread_id, shown, done.answer, done.sources, model_name)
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

    relay = {"tracer": tracer, "mask": container.guardrails.enabled, "on_finish": keep_trace}
    if thread_id is None:
        # Nowhere to save the answer, so nobody could read it later: it ends
        # when its reader leaves.
        return EventSourceResponse(sse_live(run, **relay))
    try:
        answer = live.start(user.user_id, thread_id, run, shelf=shelf.slug, **relay)
    except AlreadyAnswering:  # two questions at the same moment
        raise _still_answering() from None
    # This response only watches. Leaving it does not stop the answer.
    return EventSourceResponse(answer.watch())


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
    guard_ctx = await guard_context(container, db, user, shelf, thread_id)
    # Screen the composed question: subjects AND aspects are user-supplied,
    # and either one can carry an injection. The gate runs alongside.
    external = await outside_tools(container, db, user, shelf)
    v_in, _decision, passed, _pending = await _screen(
        guard, question, guard_ctx, service, container, user.tenant_id, meter,
        shelf.slug, external, use_router=False,
    )
    if v_in is not None and v_in.blocked:
        _bill_step(meter, refused="blocked", endpoint="compare")
        await _book(
            request, container, user, meter,
            {"style": req.style, "preset": preset,
             "endpoint": "compare", "refused": "blocked"},
        )
        return _response(
            v_in.refusal_message or _REFUSAL, [], [], _safety_info(v_in, "input")
        )

    if not passed:
        _bill_step(meter, refused="off_topic", endpoint="compare")
        await _book(
            request, container, user, meter,
            {"style": req.style, "preset": preset,
             "endpoint": "compare", "refused": "off_topic"},
        )
        return _response(CLOSED_DOMAIN_REFUSAL, [], [])

    chosen = await choose_model(request, container, user, req.model)
    with allow_external_tools(external):
        result = await _on_own_key(request, user, chosen.own_key, service.aanswer(
            question, style=req.style, thread_id=req.thread_id, user_id=user.tenant_id,
            model=chosen.model, meter=meter, shelf=shelf.slug, preset=preset,
        ))
    answer, sources, tool_calls = result.answer, result.sources, result.tool_calls
    # Before the guard can replace the text; see the note in `query` above.
    if chosen.own_key is None:
        billable_in = result.input_tokens
        billable = result.output_tokens or estimate_tokens(answer)
    else:
        billable_in, billable = meter.own_totals
    drafted = answer

    citations: CitationReport | None
    sources, citations = _review_citations(answer, result)

    safety = None
    v_out = await _guard_output(
        guard, question, answer, sources, result.graph_context, guard_ctx.corpus
    )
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
    if chosen.own_key is not None:
        await _book_own_key(
            request, user, chosen.own_key, meter, drafted,
            {"style": req.style, "preset": preset, "endpoint": "compare"},
        )
    return _response(
        answer, sources, tool_calls, safety,
        cited=citations.cited if citations else frozenset(),
    )
