"""The live answer: steps and drafts stream, the guarded answer wins.

Streaming used to cost the guarantee — tokens on the wire could not be pulled
back, so the output guard degraded to advisory and the review loop was skipped.
The live stream keeps both: the whole pipeline runs exactly as it does without
streaming, drafts are relayed while it runs, and one `final` event carries the
answer that cleared the guard. These tests pin the parts that make that true:

* the stream ends with `final`, and `final` is the guarded text — a blocked
  answer is retracted, a redacted one rewritten — whatever the drafts said;
* anything credential- or e-mail-shaped is masked before a draft leaves;
* the agent streams the run it was already making, and returns the same result;
* the review loop's reviser streams its rewrite as a new draft.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from graphrag.agent.graph import AgentSession
from graphrag.agent.live import ANSWER, REVISION, LiveChannel, active_channel, use_channel
from graphrag.api.app import create_app
from graphrag.api.streaming import (
    EMAIL_PLACEHOLDER,
    LiveFinal,
    StreamMasker,
    mask_in_flight,
    sse_live,
)
from graphrag.config.settings import APICfg, AuthCfg, RetrievalCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.safety.guardrails import GuardVerdict
from graphrag.trace import Tracer, step
from graphrag.trace import steps as registry
from graphrag.trace.store import TraceStore

# ── masking in flight ────────────────────────────────────────────────────────


def _text(events: list[dict]) -> str:
    """Replay token/replace events the way the client does."""
    shown = ""
    for ev in events:
        if ev["event"] == "token":
            shown += ev["data"]
        elif ev["event"] == "replace":
            shown = ev["data"]
    return shown


def test_an_email_split_across_tokens_never_leaves_unmasked():
    masker = StreamMasker()
    events = []
    for piece in ["Write to ", "ali", "ce@exam", "ple.com", " for access."]:
        events += masker.feed(piece)
    events += masker.flush()
    shown = _text(events)
    assert "alice@example.com" not in shown
    assert "alice" not in "".join(e["data"] for e in events)
    assert shown == f"Write to {EMAIL_PLACEHOLDER} for access."


def test_a_key_shaped_token_is_masked():
    assert "sk-abcdefghijklmnopqrstu" not in mask_in_flight(
        "the key is sk-abcdefghijklmnopqrstu ok"
    )


def test_the_last_word_is_held_until_it_is_complete():
    masker = StreamMasker()
    assert _text(masker.feed("Hello wor")) == "Hello "
    # The held part goes out once the draft ends.
    assert _text(masker.flush()) == "wor"


def test_plain_text_streams_unchanged():
    masker = StreamMasker()
    events = []
    for piece in ["The ", "robot ", "lifts ", "pallets."]:
        events += masker.feed(piece)
    events += masker.flush()
    assert _text(events) == "The robot lifts pallets."
    assert all(e["event"] == "token" for e in events)


def test_masking_off_passes_every_token_through_as_it_comes():
    masker = StreamMasker(enabled=False)
    assert masker.feed("bob@x.io ") == [{"event": "token", "data": "bob@x.io "}]


# ── the relay ────────────────────────────────────────────────────────────────


async def _collect(gen) -> list[dict]:
    return [ev async for ev in gen]


def _names(events: list[dict]) -> list[str]:
    return [e["event"] for e in events]


async def test_drafts_and_steps_stream_then_final_then_done():
    tracer = Tracer("t1", registry.QUERY, owner="alice")

    async def run() -> LiveFinal:
        channel = active_channel()
        assert channel is not None, "the run must see the channel"
        with step(registry.AGENT_RUN, question="q"):
            channel.draft(ANSWER)
            for piece in ("Robots ", "lift ", "pallets."):
                channel.token(piece)
                await asyncio.sleep(0)
            channel.end()
        return LiveFinal(answer="Robots lift pallets.", outcome="ok")

    events = await _collect(sse_live(run, tracer=tracer))
    names = _names(events)

    assert names[-1] == "done"
    assert names[-2] == "final"
    assert "step" in names and "draft" in names
    assert names.index("draft") < names.index("final")
    streamed = _text([e for e in events if e["event"] in ("token", "replace")])
    assert streamed == "Robots lift pallets."
    assert json.loads(events[-2]["data"])["answer"] == "Robots lift pallets."


async def test_the_final_answer_wins_over_what_was_streamed():
    """A guard block retracts the draft: the final event carries the refusal."""

    async def run() -> LiveFinal:
        channel = active_channel()
        channel.draft(ANSWER)
        channel.token("Something the guard will not allow. ")
        channel.end()
        return LiveFinal(
            answer="I can't help with that request.",
            safety={"action": "block", "stage": "output", "reasons": ["policy"]},
            outcome="blocked",
        )

    events = await _collect(sse_live(run))
    final = json.loads(next(e["data"] for e in events if e["event"] == "final"))
    assert final["outcome"] == "blocked"
    assert final["answer"] == "I can't help with that request."
    # The verdict also rides as its own event, for API callers that predate `final`.
    assert "safety" in _names(events)


async def test_a_failed_run_reports_a_scrubbed_error_and_still_ends():
    async def run() -> LiveFinal:
        raise RuntimeError("provider said no: https://x?key=AIzaSECRETSECRETSECRET")

    events = await _collect(sse_live(run))
    assert _names(events) == ["error", "done"]
    assert "AIzaSECRET" not in events[0]["data"]


async def test_the_finish_hook_hears_how_the_run_ended():
    heard = []

    async def run() -> LiveFinal:
        return LiveFinal(answer="ok")

    await _collect(sse_live(run, on_finish=lambda final, err: heard.append((final, err))))
    assert heard and heard[0][0].answer == "ok" and heard[0][1] is None


# ── the agent streams the run it was already making ──────────────────────────


class _ScriptedAgent:
    """A compiled-graph stand-in: replays messages, then the final state."""

    def __init__(self, chunks, final_messages):
        self._chunks = chunks
        self._final = {"messages": final_messages}

    async def ainvoke(self, _input, _config):
        return self._final

    async def astream(self, _input, _config, stream_mode=None):
        assert stream_mode == ["messages", "values"]
        for msg in self._chunks:
            yield "messages", (msg, {})
        yield "values", self._final


def _session(agent) -> AgentSession:
    return AgentSession(agent, "what lifts pallets?", {"configurable": {"thread_id": "t"}})


async def _drain(channel: LiveChannel):
    await asyncio.sleep(0)  # let call_soon_threadsafe deliver
    return [(e.kind, e.data) for e in channel.drain()]


async def test_the_streamed_run_returns_the_same_result_as_the_plain_one():
    final = [
        HumanMessage(content="what lifts pallets?"),
        AIMessage(content="", tool_calls=[{"name": "hybrid_search", "args": {}, "id": "1"}]),
        ToolMessage(content="chunks", tool_call_id="1"),
        AIMessage(content="The Pallet Pilot."),
    ]
    chunks = [
        AIMessageChunk(content="Let me look. "),
        AIMessageChunk(
            content="", tool_call_chunks=[{"name": "hybrid_search", "args": "", "id": "1"}]
        ),
        ToolMessage(content="chunks", tool_call_id="1"),
        AIMessageChunk(content="The Pallet "),
        AIMessageChunk(content="Pilot."),
    ]
    agent = _ScriptedAgent(chunks, final)

    plain = await _session(agent).arun()

    channel = LiveChannel()
    with use_channel(channel):
        streamed = await _session(agent).arun()
    events = await _drain(channel)

    assert streamed.answer == plain.answer == "The Pallet Pilot."
    assert ("tool", "hybrid_search") in events
    # Thinking out loud before the tool call is superseded by a fresh draft, so
    # the screen ends up showing exactly the answer that is returned.
    last_draft = max(i for i, (kind, _) in enumerate(events) if kind == "draft")
    after = "".join(data for kind, data in events[last_draft:] if kind == "token")
    assert after == "The Pallet Pilot."
    assert events[-1] == ("end", "")


async def test_no_channel_means_no_streaming_call_at_all():
    class _NoStream(_ScriptedAgent):
        async def astream(self, *a, **kw):  # pragma: no cover - must not run
            raise AssertionError("streamed without a reader")
            yield

    agent = _NoStream([], [HumanMessage(content="q"), AIMessage(content="answer")])
    assert (await _session(agent).arun()).answer == "answer"


# ── the reviser streams its rewrite as a new draft ───────────────────────────


async def test_a_revision_streams_as_its_own_draft():
    from graphrag.agent.review.citations import verify_citations
    from graphrag.agent.review.revise import revise

    class _LLM:
        async def astream(self, prompt, config=None):
            for piece in ("Fixed ", "answer. ", "[source: a.pdf]"):
                yield AIMessageChunk(content=piece)

        async def ainvoke(self, prompt, config=None):  # pragma: no cover
            raise AssertionError("a watched revision must stream")

    report = verify_citations("Claim. [source: ghost.pdf]", {"a.pdf"})
    channel = LiveChannel()
    with use_channel(channel):
        answer, _outcome = await revise(_LLM(), "Claim. [source: ghost.pdf]", {"a.pdf"}, report)
    events = await _drain(channel)

    assert answer == "Fixed answer. [source: a.pdf]"
    assert events[0] == ("draft", REVISION)
    assert "".join(d for k, d in events if k == "token") == answer


# ── /query end to end ────────────────────────────────────────────────────────


_CHUNKS = [
    RetrievedChunk(
        chunk_id="c1", text="Pallet Pilot is a warehouse robot.",
        source="warehouse.pdf", score=0.82, retriever="hybrid",
    )
]


class _StreamingService:
    """Answers like the agent does under a live channel: publishes its draft,
    then returns the same text as the result."""

    review_enabled = False

    def __init__(self, answer="Pallet Pilot lifts pallets [source: warehouse.pdf]."):
        self.answer = answer

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        return _CHUNKS

    async def aanswer(self, question, **kw):
        channel = active_channel()
        if channel is not None:
            channel.draft(ANSWER)
            for word in self.answer.split(" "):
                channel.token(word + " ")
            channel.end()
        return QueryResult(
            answer=self.answer, sources=_CHUNKS,
            tool_calls=[{"tool": "hybrid_search", "args": {}}],
            source_labels=[], input_tokens=100, output_tokens=20,
        )


class _Guard:
    enabled = True

    def __init__(self, verdict: GuardVerdict | None = None):
        self.verdict = verdict or GuardVerdict.allow()

    async def check_input(self, text, **kw):
        return GuardVerdict.allow()

    async def check_output(self, question, answer, **kw):
        return self.verdict


@pytest.fixture(scope="module")
def _app():
    settings = Settings(
        api=APICfg(docs_enabled=False, stream=False, rate_limit="1000/minute"),
        auth=AuthCfg(enabled=False),
        retrieval=RetrievalCfg(min_relevance=0.3),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:6399/0")
    app = create_app(Container(settings, secrets))
    return app, TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client(_app):
    app, c = _app
    app.state.query_service = _StreamingService()
    app.state.container.settings.trace.enabled = True
    app.state.trace_store = TraceStore(None)
    app.state.container.__dict__["guardrails"] = _Guard()
    c.headers.update({"X-User-Id": "alice"})
    yield c


def _sse(response) -> list[tuple[str, str]]:
    out, event, data = [], None, []
    for line in response.text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line.strip() and event:
            out.append((event, "\n".join(data)))
            event, data = None, []
    if event:
        out.append((event, "\n".join(data)))
    return out


def _final(events) -> dict:
    return json.loads(next(d for e, d in events if e == "final"))


def _ask(client, **body):
    return client.post("/query", json={"question": "what lifts pallets?", "stream": True, **body})


def test_a_streamed_question_relays_drafts_and_steps_and_ends_with_final(client):
    r = _ask(client)
    assert r.status_code == 200
    events = _sse(r)
    names = [e for e, _ in events]

    assert names[-1] == "done" and names[-2] == "final"
    assert "draft" in names and "token" in names and "step" in names
    final = _final(events)
    assert final["answer"] == "Pallet Pilot lifts pallets [source: warehouse.pdf]."
    assert final["outcome"] == "ok"
    assert final["sources"][0]["source"] == "warehouse.pdf"
    assert final["sources"][0]["cited"] is True

    steps = {json.loads(d)["name"] for e, d in events if e == "step"}
    for expected in (registry.GUARD_INPUT, registry.GATE_PROBE, registry.GUARD_OUTPUT):
        assert expected in steps


def test_a_blocked_answer_is_retracted_by_the_final_event(client):
    guard = client.app.state.container.__dict__["guardrails"]
    guard.verdict = GuardVerdict(action="block", refusal_message="Withheld.", reasons=["pii"])
    events = _sse(_ask(client))
    final = _final(events)
    assert final["outcome"] == "blocked"
    assert final["answer"] == "Withheld."
    assert final["sources"] == []
    assert final["safety"]["action"] == "block"


def test_a_redacted_answer_is_rewritten_by_the_final_event(client):
    guard = client.app.state.container.__dict__["guardrails"]
    guard.verdict = GuardVerdict(
        action="allow", modified=True, sanitized_output="Pallet Pilot lifts [REDACTED]."
    )
    final = _final(_sse(_ask(client)))
    assert final["outcome"] == "redacted"
    assert final["answer"] == "Pallet Pilot lifts [REDACTED]."


def test_an_off_topic_question_streams_the_gate_and_a_refusal(client):
    client.app.state.query_service = _StreamingService()
    client.app.state.query_service.search = lambda *a, **kw: [
        RetrievedChunk(chunk_id="x", text="t", source="s.pdf", score=0.01, retriever="h")
    ]
    events = _sse(_ask(client))
    final = _final(events)
    assert final["outcome"] == "off_topic"
    assert "draft" not in [e for e, _ in events]  # the agent never ran


def test_the_streamed_run_is_kept_for_the_inspector(client):
    trace_id = _final(_sse(_ask(client)))["trace_id"]
    assert trace_id
    stored = client.get(f"/trace/{trace_id}").json()
    assert stored["status"] == "ok"
    assert any(s["name"] == registry.GUARD_OUTPUT for s in stored["steps"])


def test_an_unstreamed_question_answers_in_one_json_response(client):
    r = client.post("/query", json={"question": "what lifts pallets?", "stream": False})
    assert r.status_code == 200
    assert r.json()["answer"].startswith("Pallet Pilot")
