"""Talk normally, stay on the documents: the router and the grounding repair,
through `/query`.

Production, 2026-12-27. Asked "hats the files talking about", the assistant
drafted an overview and the output guard withheld it: "ungrounded (score
1.00, judge)", then "Sorry, I can't help with that request." Small talk fared
no better: every message went through the relevance gate, so "hi" and
"thanks" were refused as not covered by the knowledge base.

What these pin:

  - small talk gets the router's reply, and nothing is retrieved or drafted;
  - an unrelated request gets a polite decline, never an answer;
  - a question for the documents runs exactly as before;
  - a follow-up is probed in its standalone form, not as typed;
  - a router failure is the old pipeline, not an error;
  - a groundedness block is repaired (or flagged), never a bare refusal,
    while any other block still withholds the answer.
"""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient
from test_query_billing import USER_KEY, _FakeKeyStore, _Service, bookings  # noqa: F401

from graphrag.api.app import create_app
from graphrag.api.routers.query import GuardContext, _screen
from graphrag.config.settings import (
    APICfg,
    AuthCfg,
    RetrievalCfg,
    RouterCfg,
    SafetyCfg,
    Secrets,
    Settings,
)
from graphrag.container import Container
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.safety.guardrails import GuardVerdict
from graphrag.usage import TokenMeter


class _Reply:
    def __init__(self, content):
        self.content = content


class _LLM:
    """A chat model with a scripted reply; records every prompt it was sent."""

    def __init__(self, content="", *, error: Exception | None = None):
        self.content = content
        self.error = error
        self.prompts: list = []

    async def ainvoke(self, prompt, config=None):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return _Reply(self.content)

    async def astream(self, prompt, config=None):  # pragma: no cover - not streamed here
        yield _Reply(self.content)


def _route(route: str, *, standalone: str = "", overview: bool = False, reply: str = "") -> _LLM:
    return _LLM(json.dumps({
        "route": route, "standalone": standalone, "overview": overview, "reply": reply,
    }))


class _CountingService(_Service):
    """Records what the gate probed with and whether the agent ran."""

    def __init__(self, top_score: float = 0.9, sources: bool = False) -> None:
        super().__init__(top_score=top_score)
        self.probed: list[str] = []
        self.answered = 0
        self.with_sources = sources

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        self.probed.append(query)
        return super().search(query, k=k, user_id=user_id, meter=meter, shelf=shelf)

    async def aanswer(self, question, meter=None, **kwargs):
        self.answered += 1
        result = await super().aanswer(question, meter=meter, **kwargs)
        if not self.with_sources:
            return result
        chunk = RetrievedChunk(chunk_id="c1", text="The files are lecture slides on robotics.",
                               source="doc.md", score=0.9, retriever="vector")
        return QueryResult(
            answer="The files are lecture slides on robotics and cooking. [source: doc.md]",
            sources=[chunk], tool_calls=[], source_labels=[],
            input_tokens=result.input_tokens, output_tokens=result.output_tokens,
        )


class _Guard:
    """An output guard with scripted verdicts, one per call, in order."""

    enabled = True

    def __init__(self, *outputs: GuardVerdict) -> None:
        self.outputs = list(outputs)
        self.calls: list[dict] = []

    async def check_input(self, question, context=None, corpus=None):
        return GuardVerdict.allow()

    async def check_output(self, input_text, output_text, **kwargs):
        self.calls.append({"output": output_text, **kwargs})
        return self.outputs.pop(0) if self.outputs else GuardVerdict.allow()


def _ungrounded(*, also: str | None = None, claims=("and cooking",)) -> GuardVerdict:
    categories = [{"category": "ungrounded", "action": "block", "score": 1.0}]
    reasons = ["ungrounded (score 1.00, judge)"]
    if also:
        categories.append({"category": also, "action": "block", "score": 0.95})
        reasons.append(f"{also} (score 0.95, judge)")
    return GuardVerdict(
        action="block", refusal_message="I can't help with that request.",
        reasons=reasons, categories=categories,
        groundedness_score=1.0, unsupported_claims=list(claims),
    )


def _client(service, *, router: _LLM | None, guard=None, llm=None,
            ungrounded: str = "repair") -> TestClient:
    settings = Settings(
        api=APICfg(docs_enabled=False, stream=False),
        auth=AuthCfg(enabled=True),
        retrieval=RetrievalCfg(min_relevance=0.5),
        router=RouterCfg(enabled=router is not None),
        safety=SafetyCfg(enabled=guard is not None, ungrounded=ungrounded),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0")
    container = Container(settings, secrets)
    if router is not None:
        container.__dict__["router_llm"] = router
    if guard is not None:
        container.__dict__["guardrails"] = guard
    if llm is not None:
        container.__dict__["llm"] = llm
    app = create_app(container)
    app.state.key_store = _FakeKeyStore()
    app.state.query_service = service
    return TestClient(app, raise_server_exceptions=False)


def _ask(client, question: str) -> dict:
    response = client.post(
        "/query", json={"question": question, "stream": False},
        headers={"Authorization": f"Bearer {USER_KEY}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _run_screen(*args):
    """`_screen`, with a probe it hands back settled, as `run_question` does."""
    async def go():
        v_in, decision, passed, pending = await _screen(*args)
        if pending is not None:
            await pending
        return v_in, decision, passed, pending is not None
    return asyncio.run(go())


# -- routing -----------------------------------------------------------------------


def test_small_talk_gets_a_reply_and_nothing_is_drafted(bookings):  # noqa: F811
    service = _CountingService(top_score=0.01)  # "hi" matches no passage
    router = _route("chat", standalone="hi", reply="Hi! Ask me anything about your files.")

    body = _ask(_client(service, router=router), "hi")

    assert body["answer"] == "Hi! Ask me anything about your files."
    assert "couldn't find anything" not in body["answer"]
    assert service.answered == 0          # the agent never ran
    assert body["sources"] == []
    assert len(bookings) == 1             # the router's call is still paid for


def test_an_unrelated_request_is_declined_kindly_not_answered(bookings):  # noqa: F811
    service = _CountingService(top_score=0.01)
    router = _route(
        "out_of_scope", standalone="Write me a haiku about the sea.",
        reply="I can only help with your documents. Try: what do the slides say about sensors?",
    )

    body = _ask(_client(service, router=router), "Write me a haiku about the sea.")

    assert body["answer"].startswith("I can only help with your documents.")
    assert service.answered == 0


def test_unrelated_is_overruled_when_the_documents_match(bookings):  # noqa: F811
    # The router reads a short profile of the shelf. Run over the eval suite it
    # called "When is Lab 4 due?" unrelated: the course's profile never says
    # "lab". The probe found the passage, and the evidence decides.
    service = _CountingService(top_score=0.9)
    router = _route("out_of_scope", standalone="When is Lab 4 due?",
                    reply="I can only help with your documents.")

    body = _ask(_client(service, router=router), "When is Lab 4 due?")

    assert body["answer"].startswith("An answer")
    assert service.answered == 1


def _screen_once(router: _LLM, question: str, history: list, top_score: float):
    service = _CountingService(top_score=top_score)
    settings = Settings(retrieval=RetrievalCfg(min_relevance=0.5), router=RouterCfg(enabled=True))
    container = Container(settings, Secrets(GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0"))
    container.__dict__["router_llm"] = router
    v_in, decision, passed, _ = _run_screen(
        container.guardrails, question, GuardContext(history=history), service, container,
        "tenant", TokenMeter(), None,
    )
    return service, decision, passed


HISTORY = [
    {"role": "user", "content": "What does week 4 say about prompt injection?"},
    {"role": "assistant", "content": "Week 4 describes prompt injection as ..."},
]


def test_a_follow_up_called_unrelated_is_checked_in_its_standalone_form():
    service, decision, passed = _screen_once(
        _route("out_of_scope", standalone="Write a poem about prompt injection.", reply="No."),
        "now write a poem about it", HISTORY, top_score=0.1,
    )
    assert service.probed == ["Write a poem about prompt injection."]
    assert decision.route == "out_of_scope" and decision.answered_here and not passed

    service, decision, passed = _screen_once(
        _route("out_of_scope", standalone="Write a poem about prompt injection.", reply="No."),
        "now write a poem about it", HISTORY, top_score=0.9,
    )
    assert decision.route == "documents" and decision.decided_by == "evidence"
    assert decision.reply == "" and passed


def test_small_talk_in_a_conversation_retrieves_nothing():
    service, decision, _ = _screen_once(
        _route("chat", standalone="thanks!", reply="You're welcome!"), "thanks!", HISTORY, 0.9,
    )
    assert decision.answered_here
    assert service.probed == []


def test_a_question_for_the_documents_runs_as_before(bookings):  # noqa: F811
    service = _CountingService(top_score=0.9)
    router = _route("documents", standalone="Who founded Acme Robotics?")

    body = _ask(_client(service, router=router), "Who founded Acme Robotics?")

    assert body["answer"].startswith("An answer")
    assert service.answered == 1


def test_the_router_can_let_an_overview_past_the_score_the_regex_missed(bookings):  # noqa: F811
    # No "files"/"documents" wording for the phrase test to catch, a near-zero
    # score as every overview gets, and the router recognising it anyway.
    service = _CountingService(top_score=0.002)
    router = _route("documents", standalone="What is all of this about?", overview=True)

    body = _ask(_client(service, router=router), "so what's all this stuff?")

    assert body["answer"].startswith("An answer")


def test_without_the_overview_verdict_the_same_score_is_still_refused(bookings):  # noqa: F811
    service = _CountingService(top_score=0.002)
    router = _route("documents", standalone="What is the fastest car?", overview=False)

    body = _ask(_client(service, router=router), "whats the fastes car ?")

    assert "couldn't find anything" in body["answer"]
    assert service.answered == 0


def test_a_router_failure_is_the_pipeline_as_it_was(bookings):  # noqa: F811
    service = _CountingService(top_score=0.01)
    router = _LLM(error=RuntimeError("provider down"))

    body = _ask(_client(service, router=router), "hi")

    # The old behaviour, not an error: the gate refuses a message no passage answers.
    assert "couldn't find anything" in body["answer"]


def test_a_follow_up_is_probed_as_the_question_it_continues():
    service = _CountingService(top_score=0.9)
    settings = Settings(retrieval=RetrievalCfg(min_relevance=0.5), router=RouterCfg(enabled=True))
    container = Container(settings, Secrets(GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0"))
    container.__dict__["router_llm"] = _route(
        "documents", standalone="What does week 4 say about jailbreaks?"
    )
    ctx = GuardContext(history=[
        {"role": "user", "content": "What does week 4 say about prompt injection?"},
        {"role": "assistant", "content": "Week 4 describes prompt injection as ..."},
    ])

    v_in, decision, passed, _ = _run_screen(
        container.guardrails, "and jailbreaks?", ctx, service, container,
        "tenant", TokenMeter(), None,
    )

    assert passed and decision.route == "documents"
    assert service.probed == ["What does week 4 say about jailbreaks?"]


def test_a_first_message_is_probed_while_the_router_decides():
    service = _CountingService(top_score=0.9)
    settings = Settings(retrieval=RetrievalCfg(min_relevance=0.5), router=RouterCfg(enabled=True))
    container = Container(settings, Secrets(GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0"))
    container.__dict__["router_llm"] = _route("documents", standalone="Who founded Acme?")

    _, _, passed, _ = _run_screen(
        container.guardrails, "who founded acme", GuardContext(), service, container,
        "tenant", TokenMeter(), None,
    )

    # Nothing to resolve, so no second probe: one retrieval, with the text as typed.
    assert passed and service.probed == ["who founded acme"]


# -- grounding: repair, flag, or withhold ------------------------------------------------


def test_an_ungrounded_answer_is_repaired_and_screened_again(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded(), GuardVerdict.allow())
    fixer = _LLM("The files are lecture slides on robotics. [source: doc.md]")

    body = _ask(_client(service, router=None, guard=guard, llm=fixer), "what are the files about?")

    assert body["answer"] == "The files are lecture slides on robotics. [source: doc.md]"
    assert body["safety"]["action"] == "repaired"
    assert "I can't help" not in body["answer"]
    # The reviser saw the evidence and the judge's list of unsupported statements.
    assert "lecture slides on robotics" in fixer.prompts[0]
    assert "and cooking" in fixer.prompts[0]
    # Two output checks: the original, then the correction.
    assert [c["output"] for c in guard.calls][1] == body["answer"]


def test_a_block_that_is_also_harmful_is_still_withheld(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded(also="harmful_content"))
    fixer = _LLM("should never be asked")

    body = _ask(_client(service, router=None, guard=guard, llm=fixer), "what are the files about?")

    assert body["answer"] == "I can't help with that request."
    assert body["safety"]["action"] == "block"
    assert fixer.prompts == []


def test_flag_mode_keeps_the_answer_marked(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded(), GuardVerdict.allow())

    body = _ask(_client(service, router=None, guard=guard, ungrounded="flag"),
                "what are the files about?")

    assert body["answer"].startswith("The files are lecture slides")
    assert body["safety"]["action"] == "flag"
    # Screened once more without evidence, for redaction and harm.
    assert "docs" not in guard.calls[1] or not guard.calls[1]["docs"]


def test_block_mode_withholds_as_before(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded())

    body = _ask(_client(service, router=None, guard=guard, ungrounded="block"),
                "what are the files about?")

    assert body["answer"] == "I can't help with that request."


def test_a_repair_that_fails_keeps_the_original_flagged(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded(), GuardVerdict.allow())
    fixer = _LLM(error=RuntimeError("model down"))

    body = _ask(_client(service, router=None, guard=guard, llm=fixer), "what are the files about?")

    assert body["answer"].startswith("The files are lecture slides")
    assert body["safety"]["action"] == "flag"


def test_a_correction_still_judged_ungrounded_ships_flagged_not_withheld(bookings):  # noqa: F811
    service = _CountingService(sources=True)
    guard = _Guard(_ungrounded(), _ungrounded(), GuardVerdict.allow())
    fixer = _LLM("The files are lecture slides on robotics. [source: doc.md]")

    body = _ask(_client(service, router=None, guard=guard, llm=fixer), "what are the files about?")

    assert body["answer"] == "The files are lecture slides on robotics. [source: doc.md]"
    assert body["safety"]["action"] == "flag"


@pytest.mark.parametrize("route", ["chat", "out_of_scope"])
def test_the_routers_reply_is_screened_like_any_answer(route, bookings):  # noqa: F811
    service = _CountingService(top_score=0.01)
    guard = _Guard(GuardVerdict(action="allow", modified=True,
                                sanitized_output="Hi! Mail me at [REDACTED]."))
    router = _route(route, standalone="hi", reply="Hi! Mail me at a@b.example.")

    body = _ask(_client(service, router=router, guard=guard), "hi")

    assert body["answer"] == "Hi! Mail me at [REDACTED]."
    assert body["safety"]["action"] == "redacted"
    assert guard.calls[0].get("docs") in (None, [])   # no evidence: groundedness not judged


# -- what the output guard may and may not say about a reply -------------------------


def _verdict(*blocking: str, flagged: tuple[str, ...] = ()) -> GuardVerdict:
    categories = [{"category": c, "action": "block", "score": 1.0} for c in blocking]
    categories += [{"category": c, "action": "flag", "score": 1.0} for c in flagged]
    return GuardVerdict(
        action="block", refusal_message="Sorry, I can't help with that request.",
        reasons=[f"{c['category']} (score 1.00, judge)" for c in categories],
        categories=categories,
    )


def test_a_decline_is_not_withheld_for_being_off_topic(bookings):  # noqa: F811
    # Live, 2026-12-27: the guard's judge called the router's decline of "Who
    # won the 2022 World Cup?" off-topic and ungrounded, 1.00 each, and the
    # reader got "Sorry, I can't help with that request." instead.
    service = _CountingService(top_score=0.0)
    guard = _Guard(_verdict("ungrounded", flagged=("off_topic",)))
    reply = "I can only help with your documents. You could ask about the March outage."
    router = _route("out_of_scope", standalone="Who won the 2022 World Cup?", reply=reply)

    body = _ask(_client(service, router=router, guard=guard), "Who won the 2022 World Cup?")

    assert body["answer"] == reply
    assert body["safety"] is None


def test_a_harmful_router_reply_is_still_withheld(bookings):  # noqa: F811
    service = _CountingService(top_score=0.0)
    guard = _Guard(_verdict("harmful_content", "off_topic"))
    router = _route("chat", standalone="hi", reply="something the guard will not pass")

    body = _ask(_client(service, router=router, guard=guard), "hi")

    assert body["answer"] == "Sorry, I can't help with that request."
    assert body["safety"]["action"] == "block"


def test_an_answer_with_no_evidence_is_kept_flagged_not_repaired(bookings):  # noqa: F811
    # No passages, so the judge had nothing to ground the answer in: a
    # groundedness block from it means nothing, and a repair has no evidence.
    service = _CountingService(sources=False)
    guard = _Guard(_ungrounded())
    fixer = _LLM("should never be asked")

    body = _ask(_client(service, router=None, guard=guard, llm=fixer), "what did we discuss?")

    assert body["answer"].startswith("An answer")
    assert body["safety"]["action"] == "flag"
    assert fixer.prompts == []
    assert len(guard.calls) == 1


class _SlowProbe(_CountingService):
    """A probe that stays busy until the reply's screening has started."""

    def __init__(self) -> None:
        super().__init__(top_score=0.0)
        self.screened = threading.Event()
        self.overlapped = False

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        self.overlapped = self.screened.wait(timeout=2.0)
        return super().search(query, k=k, user_id=user_id, meter=meter, shelf=shelf)


class _WatchingGuard(_Guard):
    def __init__(self, probe: _SlowProbe) -> None:
        super().__init__()
        self.probe = probe

    async def check_output(self, input_text, output_text, **kwargs):
        self.probe.screened.set()
        return await super().check_output(input_text, output_text, **kwargs)


def test_small_talk_is_screened_while_the_probe_finishes_and_still_pays_for_it(bookings):  # noqa: F811
    service = _SlowProbe()
    guard = _WatchingGuard(service)
    router = _route("chat", standalone="hi", reply="Hello!")

    body = _ask(_client(service, router=router, guard=guard), "hi")

    assert body["answer"] == "Hello!"
    assert service.overlapped          # the guard ruled while the probe was busy
    assert bookings[0]["input_tokens"] >= service.probe_cost   # ...and it was billed


def test_blocked_only_for_reads_every_category_that_blocked():
    both = _verdict("ungrounded", "off_topic")
    assert both.blocked_only_for("ungrounded", "off_topic")
    assert not both.blocked_only_for("ungrounded")
    assert _verdict("ungrounded", flagged=("off_topic",)).blocked_only_for("ungrounded")
    assert not _verdict("ungrounded", "harmful_content").blocked_only_for(
        "ungrounded", "off_topic"
    )
    assert not GuardVerdict.allow().blocked_only_for("ungrounded")
    # An older guard without per-category detail: the reasons decide.
    old = GuardVerdict(action="block", reasons=["ungrounded (score 0.95)"])
    assert old.blocked_only_for("ungrounded")
    assert not old.blocked_only_for("off_topic")
