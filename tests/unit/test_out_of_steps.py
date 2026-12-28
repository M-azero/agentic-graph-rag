"""An answer that uses every step it has still ends in an answer.

On 2026-12-28 a study request used all six tool rounds and the reader was
shown "Recursion limit of 13 reached without hitting a stop condition". These
run the real prebuilt agent with scripted models: one that searches k times and
then answers, one that answers when told it is out of steps, and one that never
stops searching.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError

from graphrag.agent import finish
from graphrag.agent.graph import AgentRunner, AgentSession
from graphrag.agent.history import LAST_CALL_NOTE, HistoryPrompt
from graphrag.agent.live import ANSWER, LiveChannel, use_channel
from graphrag.agent.tools import SourceSink
from graphrag.core.types import RetrievedChunk

CLOSING = "From what I found: pallets are lifted by the Pallet Pilot [source: doc.pdf]."


def _chunk(cid: str, text: str = "The Pallet Pilot lifts pallets.") -> RetrievedChunk:
    return RetrievedChunk(chunk_id=cid, text=text, source="doc.pdf", score=1.0, retriever="t")


class _Hybrid:
    """Every search finds a new passage, so each round adds a source."""

    def __init__(self) -> None:
        self.n = 0

    def retrieve(self, query, k):
        self.n += 1
        return [_chunk(f"c{self.n}", f"Passage {self.n} about pallets.")]


def _is_closing(messages) -> bool:
    return "<passages>" in str(messages[-1].content)


def _told_last(messages) -> bool:
    return any(isinstance(m, SystemMessage) and LAST_CALL_NOTE in m.content for m in messages)


class _Model(BaseChatModel):
    """Searches `rounds` times, then answers. `obeys` makes it answer as soon
    as it is told the step is its last; the closing call always gets CLOSING."""

    rounds: int = 99
    obeys: bool = False
    calls: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        self.calls.append(list(messages))
        if _is_closing(messages):
            reply = AIMessage(content=CLOSING)
        elif (self.obeys and _told_last(messages)) or self._searches(messages) >= self.rounds:
            reply = AIMessage(content="the answer [source: doc.pdf]")
        else:
            n = self._searches(messages) + 1
            reply = AIMessage(
                content="",
                tool_calls=[{"name": "hybrid_search", "args": {"query": f"q{n}"}, "id": f"t{n}"}],
            )
        return ChatResult(generations=[ChatGeneration(message=reply)])

    @staticmethod
    def _searches(messages) -> int:
        start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        return sum(1 for m in messages[start:] if isinstance(m, ToolMessage))


def _runner(model, **kwargs) -> AgentRunner:
    model.calls = []
    return AgentRunner(
        model, vector=None, hybrid=_Hybrid(), graph=None, embedder=None,
        max_tool_iterations=6, **kwargs,
    )


def _agent_calls(model) -> list:
    return [c for c in model.calls if not _is_closing(c)]


# -- the limit ---------------------------------------------------------------------


def test_six_searches_then_an_answer_is_kept():
    """Under the old odd limit this answer was written and then thrown away."""
    model = _Model(rounds=6)
    result = asyncio.run(_runner(model).session("what lifts pallets?").arun())
    assert result.answer == "the answer [source: doc.pdf]"
    assert len(result.tool_calls) == 6
    assert not any(_is_closing(c) for c in model.calls)


def test_the_step_limit_is_even_and_leaves_room_for_the_rounds():
    runner = _runner(_Model())
    assert runner._recursion_limit == 2 * 6 + 2
    assert runner._recursion_limit % 2 == 0


# -- the last call is told it is the last ------------------------------------------


def test_only_the_last_call_is_told_it_is_the_last():
    model = _Model(obeys=True)
    result = asyncio.run(_runner(model).session("what lifts pallets?").arun())
    calls = _agent_calls(model)
    assert result.answer == "the answer [source: doc.pdf]"
    assert len(calls) == 7  # six searches and the answer, no closing call
    assert [_told_last(c) for c in calls] == [False] * 6 + [True]
    assert not any(_is_closing(c) for c in model.calls)


def test_history_prompt_adds_the_note_only_near_the_end():
    prompt = HistoryPrompt("SYSTEM")
    messages = [HumanMessage(content="q")]
    for left, told in ((None, False), (13, False), (3, False), (2, True), (1, True)):
        state = {"messages": messages}
        if left is not None:
            state["remaining_steps"] = left
        sent = prompt(state)
        assert sent[0].content.startswith("SYSTEM")
        assert (LAST_CALL_NOTE in sent[0].content) is told


# -- a model that never stops searching ----------------------------------------------


def test_a_model_that_never_stops_gets_an_answer_from_what_it_found():
    model = _Model()
    result = asyncio.run(_runner(model).session("what lifts pallets?").arun())
    assert result.answer == CLOSING
    assert finish.OUT_OF_STEPS not in result.answer
    assert "Recursion limit" not in result.answer
    # The closing call read the passages the searches found, fenced as tools fence them.
    closing = [c for c in model.calls if _is_closing(c)]
    assert len(closing) == 1
    prompt = closing[0][-1].content
    for n in range(1, 7):
        assert f"Passage {n} about pallets." in prompt
    assert "[source: doc.pdf]" in prompt
    assert "what lifts pallets?" in prompt
    # It carries the job's system message, and no tool traffic.
    assert isinstance(closing[0][0], SystemMessage)
    assert not any(isinstance(m, ToolMessage) for m in closing[0])
    assert len(result.sources) == 6


def test_the_closing_answer_replaces_the_stock_sentence_in_the_saved_chat():
    model = _Model()
    runner = _runner(model, checkpointer=InMemorySaver())
    first = asyncio.run(runner.session("first question", thread_id="t").arun())
    assert first.answer == CLOSING

    agent = runner.session("x", thread_id="t")._agent
    saved = agent.get_state({"configurable": {"thread_id": "t"}}).values["messages"]
    texts = [m.content for m in saved if isinstance(m, AIMessage) and m.content]
    assert texts[-1] == CLOSING
    assert finish.OUT_OF_STEPS not in texts

    # The next question's history holds what the reader was told.
    model.rounds = 0
    asyncio.run(runner.session("second question", thread_id="t").arun())
    sent = _agent_calls(model)[-1]
    assert [m.content for m in sent if isinstance(m, AIMessage)] == [CLOSING]


def test_the_closing_answer_streams_as_a_fresh_answer_draft():
    model = _Model()
    session = _runner(model).session("what lifts pallets?")

    async def go():
        channel = LiveChannel()  # needs the running loop
        with use_channel(channel):
            result = await session.arun()
        await asyncio.sleep(0)
        return result, [(e.kind, e.data) for e in channel.drain()]

    result, events = asyncio.run(go())
    assert result.answer == CLOSING
    last_draft = max(i for i, e in enumerate(events) if e == ("draft", ANSWER))
    tail = events[last_draft:]
    assert "".join(d for k, d in tail if k == "token") == CLOSING
    assert tail[-1][0] == "end"


def test_the_sync_run_closes_the_same_way():
    model = _Model()
    result = _runner(model).session("what lifts pallets?").run()
    assert result.answer == CLOSING


# -- the safety net: a run that raises anyway -------------------------------------------


class _Raising:
    """A compiled-graph stand-in that hits the limit."""

    checkpointer = None

    async def ainvoke(self, _input, _config):
        raise GraphRecursionError("Recursion limit of 13 reached without hitting a stop condition.")

    def invoke(self, _input, _config):
        raise GraphRecursionError("Recursion limit of 13 reached without hitting a stop condition.")


def test_a_run_that_raises_closes_from_the_collected_passages():
    model = _Model()
    model.calls = []
    sink = SourceSink()
    sink.add([_chunk("found", "Evidence the run found before it ran out.")])
    session = AgentSession(
        _Raising(), "what lifts pallets?", {"configurable": {"thread_id": "t"}},
        sink=sink, model=model, system="SYSTEM",
    )
    result = asyncio.run(session.arun())
    assert result.answer == CLOSING
    assert "Evidence the run found before it ran out." in model.calls[-1][-1].content
    assert model.calls[-1][0].content == "SYSTEM"


def test_without_a_model_the_error_is_not_swallowed():
    session = AgentSession(_Raising(), "q", {"configurable": {"thread_id": "t"}})
    with pytest.raises(GraphRecursionError):
        asyncio.run(session.arun())


def test_an_answer_written_before_the_raise_is_kept_without_another_call():
    messages = [
        HumanMessage(content="q"),
        AIMessage(content="", tool_calls=[{"name": "hybrid_search", "args": {}, "id": "1"}]),
        ToolMessage(content="passages", tool_call_id="1"),
        AIMessage(content="the answer it wrote"),
    ]
    assert finish.written_answer(messages)
    assert not finish.written_answer(messages[:-1])
    assert not finish.written_answer([*messages[:-1], AIMessage(content=finish.OUT_OF_STEPS)])


# -- the pieces ---------------------------------------------------------------------------


def test_ran_out_spots_only_the_stock_sentence():
    assert finish.ran_out({"messages": [AIMessage(content=finish.OUT_OF_STEPS)]})
    assert not finish.ran_out({"messages": [AIMessage(content="an answer")]})
    assert not finish.ran_out({"messages": []})
    assert not finish.ran_out(None)


def test_with_answer_takes_the_stock_sentences_place():
    stock = AIMessage(content=finish.OUT_OF_STEPS, id="m1")
    messages, reply = finish.with_answer([HumanMessage(content="q"), stock], "real")
    assert reply.id == "m1" and messages[-1] is reply and len(messages) == 2
    _, empty = finish.with_answer([HumanMessage(content="q")], "  ")
    assert empty.content == finish.FALLBACK


def test_evidence_fits_the_budget_and_puts_graph_text_first():
    sink = SourceSink()
    sink.add([_chunk(f"c{i}", "x" * 3000) for i in range(20)])
    sink.note_label("exam-papers", "Dr A sets three essay questions every year.")
    text = finish.evidence_text(sink, budget=10_000)
    assert len(text) <= 10_000
    assert text.startswith("[source: exam-papers]")
    assert "[chunk: c0]" in text and "[chunk: c19]" not in text
    assert finish.evidence_text(None) == "(none)"
    assert finish.evidence_text(SourceSink()) == "(none)"


def test_the_closing_prompt_keeps_earlier_turns_as_question_and_answer():
    messages = [
        HumanMessage(content="earlier question"),
        AIMessage(content="", tool_calls=[{"name": "hybrid_search", "args": {}, "id": "1"}]),
        ToolMessage(content="old passages", tool_call_id="1"),
        AIMessage(content="earlier answer"),
        HumanMessage(content="current question"),
        AIMessage(content=finish.OUT_OF_STEPS),
    ]
    sent = finish.finish_messages("SYSTEM", messages, "current question", "(none)")
    assert [type(m).__name__ for m in sent] == [
        "SystemMessage", "HumanMessage", "AIMessage", "HumanMessage",
    ]
    assert sent[1].content == "earlier question" and sent[2].content == "earlier answer"
    assert "old passages" not in str([m.content for m in sent])
    assert "current question" in sent[-1].content
