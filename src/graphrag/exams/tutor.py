"""Help with the practice questions of this conversation: a hint, one step
explained, the whole solution, or where the student's own way goes wrong.

The agent cannot do this. It may state only what a search returned this turn,
and the numbers of a practice question are in no document. Here the question and
its marking scheme are the evidence, with the passages that teach the method
beside them, and one model call answers.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from typing import Any

from graphrag.agent.live import ANSWER, active_channel
from graphrag.agent.review.citations import source_key
from graphrag.core.logging import get_logger
from graphrag.core.messages import content_to_text
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.exams import prompts
from graphrag.exams.examiner import Examiner, Search, cited, tagged, with_sources
from graphrag.exams.figures import worked_out
from graphrag.exams.layout import PaperQuestion, named_questions, outline, questions
from graphrag.exams.prompts import fill
from graphrag.trace import step
from graphrag.trace import steps as trace_steps

log = get_logger(__name__)

_MAX_QUESTIONS_CHARS = 30_000
_PASSAGE_CHARS = 1200
_TURNS, _TURN_CHARS = 4, 700

_THINK = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL | re.IGNORECASE)
# "### Q3" followed by a quoted answer is how a practice question is laid out,
# and an explanation of one must not be taken for a new one.
_QUESTION_HEADING = re.compile(r"^(#{1,6}[ \t]*)Q(\d{1,3})\b", re.MULTILINE | re.IGNORECASE)


def _about(paper: str, *said: str) -> list[PaperQuestion]:
    """The questions a message names, in its own words or, failing that, in the
    words it was understood by; every question when it names none."""
    asked = questions(paper)
    for text in said:
        named = [q for q in asked if q.number in named_questions(text)]
        if named:
            return named
    return asked


def _shown(chosen: Sequence[PaperQuestion]) -> str:
    parts, size = [], 0
    for q in chosen:
        part = fill(
            prompts.MARK_ONE, number=q.number,
            marks=f"{q.kind}, {q.marks:g} marks" if q.marks else q.kind or "no marks",
            question=q.question, solution=q.solution,
            facts=prompts.computed(worked_out(q.question)),
        )
        size += len(part)
        if parts and size > _MAX_QUESTIONS_CHARS:
            break
        parts.append(part)
    return "\n".join(parts)


def _so_far(history: Sequence[dict[str, str]]) -> str:
    """The last turns, so "and the next part?" is understood. A paper among
    them is cut to its opening: its questions are given above."""
    lines = []
    for turn in list(history)[-_TURNS:]:
        who = "You" if turn.get("role") == "assistant" else "Student"
        text = " ".join(sanitize_untrusted(str(turn.get("content") or ""), 2000).split())
        lines.append(f"{who}: {text[:_TURN_CHARS]}")
    return "\n".join(lines) or "(this is the first message about them)"


async def explain(
    asked: str,
    paper: str,
    *,
    llm: Any,
    search: Search,
    understood: str = "",
    sources: Sequence[RetrievedChunk] = (),
    history: Sequence[dict[str, str]] = (),
    meter: Any = None,
    timeout_s: float = 120.0,
) -> QueryResult:
    """An answer to a message about the practice questions in `paper`.

    `understood` is the router's standalone version of the message ("explain
    part b of Q3"), `sources` the passages the paper was written from."""
    chosen = _about(paper, asked, understood)
    with step(
        trace_steps.PAPER_EXPLAIN, question=asked, about=[q.number for q in chosen],
    ) as s:
        desk = Examiner(llm, search=search, meter=meter, timeout_s=timeout_s)
        topics = list(dict.fromkeys(q.topic for q in chosen if q.topic))[:2]
        found = await asyncio.gather(*(desk.find(t, 4) for t in topics))
        tags: dict[str, RetrievedChunk] = {}
        passages = tagged(
            list({c.chunk_id: c for result in found for c in result}.values())[:6],
            _PASSAGE_CHARS, tags,
        )
        rest = outline(paper) if len(chosen) < len(questions(paper)) else ""
        user = fill(
            prompts.TUTOR_USER, questions=_shown(chosen),
            rest=f"\nThe other questions, in short:\n{rest}\n" if rest else "",
            passages=passages or "(none found)", history=_so_far(history),
            asked=re.sub(r"</?student>", "", sanitize_untrusted(asked, 8000), flags=re.IGNORECASE),
        )
        text = await _write(llm, prompts.TUTOR_SYSTEM, user, meter, timeout_s)
        if not text:
            raise RuntimeError("the tutor wrote nothing")
        # The marking schemes cite by name, and a model copies what it reads.
        for n, chunk in enumerate(sources, 1):
            tags[f"P{n}"] = chunk
            text = text.replace(f"[source: {source_key(chunk.source)}]", f"[source: P{n}]")
        answer = _QUESTION_HEADING.sub(r"\1Question \2", with_sources(text, tags))
        used = list({tags[t].chunk_id: tags[t] for t in cited(text) if t in tags}.values())
        s.output(answer=answer, sources=len(used))
    tokens_in, tokens_out = meter.totals if meter is not None else (0, 0)
    return QueryResult(
        answer=answer, sources=used, input_tokens=tokens_in, output_tokens=tokens_out,
    )


async def _write(llm: Any, system: str, user: str, meter: Any, timeout_s: float) -> str:
    """The reply, shown as it is written when somebody is watching."""
    prompt = [("system", system), ("human", user)]
    config = {"callbacks": [meter]} if meter is not None else {}
    channel = active_channel()
    async with asyncio.timeout(timeout_s):
        if channel is None:
            reply = await llm.ainvoke(prompt, config=config)
            return _THINK.sub("", content_to_text(reply.content)).strip()
        channel.draft(ANSWER)
        parts: list[str] = []
        try:
            async for chunk in llm.astream(prompt, config=config):
                text = content_to_text(chunk.content)
                if text:
                    parts.append(text)
                    channel.token(text)
        finally:
            channel.end()
    return _THINK.sub("", "".join(parts)).strip()


__all__ = ["explain"]
