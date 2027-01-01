"""What the model is sent of the conversation so far.

The checkpointer keeps every turn whole: each question, every tool call, every
passage a search returned, and each answer. Sending all of that back on every
later model call is what made long chats expensive. A five-turn chat re-sent
four turns of search results it would never look at again, on every call of
every new answer.

So only the current turn goes in whole. Earlier turns are reduced to what a
person would remember of them, the question and the answer, and only the
recent ones are kept. The answers keep their citations, so "say more about
that" still knows which source "that" was, and searching again brings the
passages back when they are needed.

The system prompt and the tool list come first and never change, so providers
that cache the start of a prompt keep caching them; within one answer the
whole history before the current turn is identical from call to call, too.
The one exception is an answer's last possible model call, whose system
message also says that it is the last (see `agent.finish`).

Only what is sent changes: the saved conversation keeps everything.
"""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from graphrag.core.messages import content_to_text

# Earlier turns kept, counted in questions.
KEEP_TURNS = 6
# The most recent earlier answers are kept whole: a follow-up such as "grade my
# answers" or "make that a table" needs the full text of what it refers to.
FULL_ANSWERS = 2
# Older answers are cut to this many characters.
OLDER_ANSWER_CHARS = 1500

# Steps left at the model call that can no longer use a tool and still finish:
# 1 under the even step limit the agent runs with (see `agent.finish`), and 2
# would be the last such call under an odd one, so both are covered.
LAST_CALL_STEPS = 2
LAST_CALL_NOTE = (
    "This is the last step of this answer: no more tool calls are possible. "
    "Write the answer now from what the tools returned above, with its "
    "[source: ...] citations, and say plainly what that does not cover."
)


def compact_history(
    messages: Sequence[BaseMessage],
    *,
    keep_turns: int = KEEP_TURNS,
    full_answers: int = FULL_ANSWERS,
    older_answer_chars: int = OLDER_ANSWER_CHARS,
) -> list[BaseMessage]:
    """The messages to send: earlier turns as question and answer, the current
    turn (from the last question on) untouched."""
    starts = [i for i, m in enumerate(messages) if isinstance(m, HumanMessage)]
    if len(starts) <= 1:
        return list(messages)
    current = starts[-1]

    turns: list[tuple[HumanMessage, str]] = []
    for n, start in enumerate(starts[:-1]):
        end = starts[n + 1]
        answer = ""
        for m in messages[start + 1:end]:
            if isinstance(m, AIMessage):
                text = content_to_text(m.content).strip()
                if text:
                    answer = text  # the last words of the turn are its answer
        if answer:  # a turn that produced nothing tells the model nothing
            turns.append((messages[start], answer))  # type: ignore[arg-type]

    turns = turns[-keep_turns:] if keep_turns > 0 else []
    kept: list[BaseMessage] = []
    for n, (question, answer) in enumerate(turns):
        recent = n >= len(turns) - full_answers
        if not recent and len(answer) > older_answer_chars:
            answer = answer[:older_answer_chars].rstrip() + " …"
        kept.append(question)
        kept.append(AIMessage(content=answer))
    return kept + list(messages[current:])


def unfinished(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    """What a run that was cut off left half done: each request for tools whose
    results never all came, together with the results that did.

    A run stopped in the middle of a search leaves exactly that in the saved
    conversation, and the agent refuses to answer in a conversation that holds
    one. Without mending (`AgentSession`), every later question in it failed.
    """
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    asked: list[BaseMessage] = []
    calls: set[str | None] = set()
    for m in messages:
        if isinstance(m, AIMessage) and any(tc["id"] not in answered for tc in m.tool_calls):
            asked.append(m)
            calls.update(tc["id"] for tc in m.tool_calls)
    return asked + [
        m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id in calls
    ]


class HistoryPrompt:
    """The agent's prompt: the system message, then the compacted history.

    A callable rather than a string, so it runs inside the model node on every
    call (no extra graph step, which would shift the step limit). `text` keeps
    the system message readable for callers and tests.

    It also sees the steps the run has left, and on the last call that can
    still finish it adds `LAST_CALL_NOTE`, so the model answers from what it
    has instead of asking for a search there is no room for.
    """

    __slots__ = ("_last", "_system", "text")

    def __init__(self, text: str) -> None:
        self.text = text
        self._system = SystemMessage(content=text)
        self._last = SystemMessage(content=f"{text}\n\n{LAST_CALL_NOTE}")

    def __call__(self, state) -> list[BaseMessage]:
        if isinstance(state, dict):
            messages, left = state["messages"], state.get("remaining_steps")
        else:
            messages, left = state.messages, getattr(state, "remaining_steps", None)
        last = left is not None and left <= LAST_CALL_STEPS
        return [self._last if last else self._system, *compact_history(messages)]

    def __str__(self) -> str:
        return self.text


def tool_traffic(messages: Sequence[BaseMessage]) -> int:
    """How many tool messages a list carries (for tests and traces)."""
    return sum(1 for m in messages if isinstance(m, ToolMessage))


__all__ = [
    "LAST_CALL_NOTE",
    "LAST_CALL_STEPS",
    "HistoryPrompt",
    "compact_history",
    "tool_traffic",
    "unfinished",
]
