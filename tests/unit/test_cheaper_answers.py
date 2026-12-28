"""Cheaper answers: what the model is sent, and what it is not.

Three savings, each pinned here:
- earlier turns go to the model as question and answer only (no old search
  results), and only the recent ones;
- a passage already shown in this answer is named, not sent again;
- a search result is whole passages within a smaller budget, never a passage
  cut off mid-sentence, and only the passages shown become the sources.
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from graphrag.agent import tools as tools_mod
from graphrag.agent.graph import AgentRunner
from graphrag.agent.history import HistoryPrompt, compact_history, tool_traffic
from graphrag.agent.tools import _present, collect_sources, fresh_reading
from graphrag.core.types import RetrievedChunk


def _chunk(cid: str, chars: int = 200, source: str = "doc.pdf") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=cid, text=("w" * (chars - 1)) + ".", source=source, score=1.0, retriever="t"
    )


def _turn(n: int, answer: str | None = None) -> list:
    call = {"name": "hybrid_search", "args": {"query": f"q{n}"}, "id": f"c{n}"}
    return [
        HumanMessage(content=f"question {n}"),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(content=f"passages for {n} " * 50, tool_call_id=f"c{n}"),
        AIMessage(content=answer if answer is not None else f"answer {n} [source: doc.pdf]"),
    ]


# -- history -------------------------------------------------------------------

def test_earlier_turns_lose_their_tool_traffic_and_keep_question_and_answer():
    messages = _turn(1) + _turn(2) + [HumanMessage(content="question 3")]
    sent = compact_history(messages)
    assert tool_traffic(sent) == 0
    assert [m.content for m in sent] == [
        "question 1", "answer 1 [source: doc.pdf]",
        "question 2", "answer 2 [source: doc.pdf]",
        "question 3",
    ]
    # The answers keep no tool calls: a call without its result is invalid.
    assert all(not getattr(m, "tool_calls", None) for m in sent)


def test_the_current_turn_is_sent_whole():
    current = _turn(3)[:3]  # question, tool call, tool result: mid-answer
    sent = compact_history(_turn(1) + current)
    assert sent[-3:] == current
    assert tool_traffic(sent) == 1


def test_only_recent_turns_are_kept_and_older_answers_are_cut():
    long = "x" * 5000
    messages = []
    for n in range(10):
        messages += _turn(n, answer=long)
    messages.append(HumanMessage(content="now"))
    sent = compact_history(messages, keep_turns=6, full_answers=2, older_answer_chars=1500)
    questions = [m.content for m in sent if isinstance(m, HumanMessage)]
    assert questions == [f"question {n}" for n in range(4, 10)] + ["now"]
    answers = [m.content for m in sent if isinstance(m, AIMessage)]
    assert all(len(a) <= 1502 for a in answers[:-2])  # cut, with an ellipsis
    assert answers[-2:] == [long, long]  # the two most recent stay whole


def test_a_turn_without_an_answer_is_dropped():
    messages = _turn(1, answer="") + _turn(2) + [HumanMessage(content="q3")]
    sent = compact_history(messages)
    assert [m.content for m in sent][0] == "question 2"


def test_a_first_question_is_untouched():
    messages = [HumanMessage(content="hello")]
    assert compact_history(messages) == messages


def test_history_prompt_puts_the_system_message_first():
    prompt = HistoryPrompt("SYSTEM")
    sent = prompt({"messages": _turn(1) + [HumanMessage(content="q2")]})
    assert isinstance(sent[0], SystemMessage) and sent[0].content == "SYSTEM"
    assert str(prompt) == "SYSTEM" and prompt.text == "SYSTEM"


# -- one answer's reading --------------------------------------------------------

def test_whole_passages_within_the_budget_and_only_those_become_sources():
    chunks = [_chunk(f"c{i}", chars=1500) for i in range(8)]
    with collect_sources() as sink, fresh_reading():
        out = _present(chunks)
    assert len(out) <= tools_mod._MAX_TOOL_OUTPUT_CHARS
    assert "…[truncated]" not in out
    shown = [c.chunk_id for c in sink.chunks]
    assert 1 <= len(shown) < 8
    for cid in shown:
        assert f"[chunk: {cid}]" in out
    # The best-ranked passage always comes first.
    assert shown[0] == "c0"


def test_a_repeat_is_named_not_resent():
    first = [_chunk("a"), _chunk("b")]
    second = [_chunk("b"), _chunk("c")]
    with collect_sources() as sink, fresh_reading():
        _present(first)
        out = _present(second)
    assert out.count("<untrusted_data") == 1  # only "c" is sent in full
    assert "already shown above" in out and "[chunk: b]" in out
    assert [c.chunk_id for c in sink.chunks] == ["a", "b", "c"]


def test_each_run_reads_afresh():
    """A review loop's second pass shares the sink but not the transcript."""
    with collect_sources() as sink:
        with fresh_reading():
            _present([_chunk("a")])
        with collect_sources(sink), fresh_reading():
            out = _present([_chunk("a")])
    assert "<untrusted_data" in out


def test_outside_a_run_everything_is_shown():
    out = _present([_chunk("a"), _chunk("a")])
    assert out.count("<untrusted_data") == 2


def test_no_results_still_says_so():
    assert _present([]) == "No results."


# -- end to end: the second answer does not resend the first one's searches ------

class _Scripted(BaseChatModel):
    """Calls hybrid_search once per question, then answers; records its input."""

    seen: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        self.seen.append(list(messages))
        last = messages[-1]
        if isinstance(last, HumanMessage):
            reply = AIMessage(
                content="",
                tool_calls=[{"name": "hybrid_search", "args": {"query": "x"}, "id": "t"}],
            )
        else:
            reply = AIMessage(content="the answer [source: doc.pdf]")
        return ChatResult(generations=[ChatGeneration(message=reply)])


class _Hybrid:
    def retrieve(self, query, k):
        return [_chunk("only", chars=900)]


def test_a_follow_up_does_not_resend_the_first_answers_search_results():
    model = _Scripted()
    model.seen = []
    runner = AgentRunner(
        model, vector=None, hybrid=_Hybrid(), graph=None, embedder=None,
        checkpointer=InMemorySaver(),
    )
    runner.session("first question", thread_id="t1").run()
    runner.session("second question", thread_id="t1").run()

    second_answer_calls = model.seen[2:]
    assert second_answer_calls, "the follow-up made no model call"
    first_call = second_answer_calls[0]
    assert tool_traffic(first_call) == 0  # the first turn's search is gone
    assert [m.content for m in first_call if isinstance(m, HumanMessage)] == [
        "first question", "second question",
    ]
