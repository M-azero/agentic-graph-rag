"""An answer belongs to its conversation, not to the page that asked for it.

Opening another chat used to close the connection, and closing the connection
cancelled the answer. Nothing of it was kept, and a run cut off in the middle
of a search also left the conversation unable to answer anything ever again.
These pin the repair: an answer runs to its end whoever is watching, readers
may come and go, stopping is a request of its own, and a conversation whose
last run was cut off still works.
"""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from graphrag.agent.graph import AgentRunner
from graphrag.agent.history import unfinished
from graphrag.agent.live import ANSWER, active_channel
from graphrag.api import live_answers
from graphrag.api.live_answers import AlreadyAnswering, LiveAnswers
from graphrag.api.streaming import LiveFinal


class Run:
    """An answer that says half, waits to be let go, then says the rest."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.go_on = asyncio.Event()
        self.finished = False
        self.cancelled = False

    async def __call__(self) -> LiveFinal:
        channel = active_channel()
        channel.draft(ANSWER)
        channel.token("Half an ")
        self.started.set()
        try:
            await self.go_on.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        channel.token("answer.")
        channel.end()
        self.finished = True
        return LiveFinal(answer="Half an answer.")


async def _read(answer) -> list[dict]:
    return [event async for event in answer.watch()]


def _names(events: list[dict]) -> list[str]:
    return [e["event"] for e in events]


def _text(events: list[dict]) -> str:
    return "".join(e["data"] for e in events if e["event"] == "token")


def _final(events: list[dict]) -> str:
    return json.loads(next(e["data"] for e in events if e["event"] == "final"))["answer"]


# ── readers come and go ───────────────────────────────────────────────────────


async def test_an_answer_goes_on_when_its_reader_leaves():
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    reader = asyncio.create_task(_read(answer))
    await run.started.wait()
    await asyncio.sleep(0.05)

    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    assert answers.is_answering("alice", "chat-1")

    run.go_on.set()
    events = await asyncio.wait_for(_read(answer), 5)
    assert run.finished and not run.cancelled
    assert _final(events) == "Half an answer."


async def test_a_reader_who_comes_back_gets_it_from_the_first_word():
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    await run.started.wait()
    await asyncio.sleep(0.2)  # said, and nobody was listening
    late = asyncio.create_task(_read(answer))
    await asyncio.sleep(0.05)
    run.go_on.set()
    events = await asyncio.wait_for(late, 5)
    assert _text(events) == "Half an answer."
    assert _names(events)[-1] == "done"


async def test_everyone_watching_sees_the_same_answer():
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    page, phone = asyncio.create_task(_read(answer)), asyncio.create_task(_read(answer))
    await run.started.wait()
    run.go_on.set()
    first, second = await asyncio.wait_for(asyncio.gather(page, phone), 5)
    assert first == second
    assert _final(first) == "Half an answer."


async def test_several_conversations_are_answered_side_by_side():
    answers, one, two = LiveAnswers(), Run(), Run()
    first = answers.start("alice", "chat-1", one)
    second = answers.start("alice", "chat-2", two)
    await asyncio.gather(one.started.wait(), two.started.wait())
    assert answers.answering("alice") == {"chat-1", "chat-2"}

    two.go_on.set()
    await asyncio.wait_for(_read(second), 5)
    assert answers.answering("alice") == {"chat-1"}
    one.go_on.set()
    assert _final(await asyncio.wait_for(_read(first), 5)) == "Half an answer."


async def test_one_conversation_answers_one_question_at_a_time():
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    with pytest.raises(AlreadyAnswering):
        answers.start("alice", "chat-1", Run())
    # Somebody else's conversation is none of its business.
    other = answers.start("bob", "chat-1", Run())
    await other.stop()
    run.go_on.set()
    await asyncio.wait_for(_read(answer), 5)
    again = answers.start("alice", "chat-1", Run())
    assert again.running
    await again.stop()


# ── stopping ──────────────────────────────────────────────────────────────────


async def test_stopping_ends_the_run_and_tells_whoever_watches():
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    reader = asyncio.create_task(_read(answer))
    await run.started.wait()

    assert await answers.stop("alice", "chat-1") is True
    assert run.cancelled, "the run must have let go before stop() returns"
    assert not answers.is_answering("alice", "chat-1")
    events = await asyncio.wait_for(reader, 5)
    assert _names(events)[-2:] == ["stopped", "done"]
    assert "final" not in _names(events)
    assert await answers.stop("alice", "chat-1") is False


async def test_a_run_that_loses_the_first_cancellation_is_stopped_all_the_same(monkeypatch):
    """`asyncio.wait_for` does that until Python 3.12, when what it waits for
    arrives at the same moment."""
    monkeypatch.setattr(live_answers, "STOP_SECONDS", 0.3)

    class Deaf(Run):
        async def __call__(self) -> LiveFinal:
            self.started.set()
            with contextlib.suppress(asyncio.CancelledError):
                await self.go_on.wait()
            return await super().__call__()

    answers, run = LiveAnswers(), Deaf()
    answers.start("alice", "chat-1", run)
    await run.started.wait()
    assert await answers.stop("alice", "chat-1") is True
    assert run.cancelled and not run.finished


async def test_an_answer_stopped_before_its_first_step_frees_the_conversation():
    """A task cancelled before it starts never runs its own `finally`."""
    answers, run = LiveAnswers(), Run()
    answer = answers.start("alice", "chat-1", run)
    await answers.stop("alice", "chat-1")
    assert not answers.is_answering("alice", "chat-1")
    assert _names(await asyncio.wait_for(_read(answer), 5)) == ["stopped", "done"]


async def test_deleting_a_shelf_or_an_account_stops_only_what_belongs_to_it():
    answers = LiveAnswers()
    for owner, thread, shelf in (
        ("alice", "a1", ""), ("alice", "a2", "exams"), ("bob", "b1", "exams"),
    ):
        answers.start(owner, thread, Run(), shelf=shelf)
    await asyncio.sleep(0.05)

    assert await answers.stop_all("alice", shelf="exams") == 1
    assert answers.answering("alice") == {"a1"}
    assert await answers.stop_all("alice") == 1
    assert answers.answering("bob") == {"b1"}
    assert await answers.stop_all() == 1


# ── ends that are not an answer ───────────────────────────────────────────────


async def test_a_failed_run_ends_for_its_readers_and_frees_the_conversation():
    async def run() -> LiveFinal:
        raise RuntimeError("the provider is down")

    answers = LiveAnswers()
    events = await asyncio.wait_for(_read(answers.start("alice", "chat-1", run)), 5)
    assert _names(events) == ["error", "done"]
    await asyncio.sleep(0)
    assert not answers.is_answering("alice", "chat-1")


async def test_a_run_that_never_ends_is_ended(monkeypatch):
    monkeypatch.setattr(live_answers, "MAX_SECONDS", 0.2)
    answers, run = LiveAnswers(), Run()
    events = await asyncio.wait_for(_read(answers.start("alice", "chat-1", run)), 5)
    assert _names(events)[-2:] == ["error", "done"]
    assert "took too long" in events[-2]["data"]
    await asyncio.sleep(0.05)
    assert run.cancelled


async def test_a_finished_answer_can_be_followed_for_a_moment_then_is_let_go(monkeypatch):
    monkeypatch.setattr(live_answers, "KEEP_SECONDS", 0.1)
    answers, run = LiveAnswers(), Run()
    run.go_on.set()
    await asyncio.wait_for(_read(answers.start("alice", "chat-1", run)), 5)
    await asyncio.sleep(0)
    kept = answers.get("alice", "chat-1")
    assert kept is not None and _final(await _read(kept)) == "Half an answer."
    await asyncio.sleep(0.2)
    assert answers.get("alice", "chat-1") is None


# ── the conversation's own memory survives a cut ──────────────────────────────


def _asks(*ids: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "slow", "args": {}, "id": i} for i in ids])


def test_a_search_that_never_came_back_is_what_counts_as_unfinished():
    done = [HumanMessage("q1"), _asks("a"), ToolMessage("found", tool_call_id="a"), AIMessage("A.")]
    assert unfinished(done) == []
    cut = _asks("b", "c")
    half = ToolMessage("found one of the two", tool_call_id="b")
    assert unfinished([*done, HumanMessage("q2"), cut, half]) == [cut, half]


class _SearchesOnce(BaseChatModel):
    """Searches on its first turn, answers on every later one."""

    turns: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.turns += 1
        reply = _asks("call-1") if self.turns == 1 else AIMessage("A full answer.")
        return ChatResult(generations=[ChatGeneration(message=reply)])


async def test_a_conversation_cut_off_mid_search_can_still_be_asked(monkeypatch):
    searching = asyncio.Event()

    @tool
    async def slow() -> str:
        """A search that takes a while."""
        searching.set()
        await asyncio.sleep(30)
        return "found"

    monkeypatch.setattr("graphrag.agent.graph.build_tools", lambda ctx: [slow])
    runner = AgentRunner(_SearchesOnce(), None, None, None, None, checkpointer=MemorySaver())

    first = asyncio.create_task(runner.session("first question", thread_id="t").arun())
    await asyncio.wait_for(searching.wait(), 10)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first

    again = runner.session("second question", thread_id="t")
    assert (await again.arun()).answer == "A full answer."
    saved = [m.content for m in (await again._asaved())["messages"]]
    assert saved == ["first question", "second question", "A full answer."]

    third = await runner.session("third question", thread_id="t").arun()
    assert third.answer == "A full answer."
