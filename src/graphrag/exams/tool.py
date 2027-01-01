"""The `exam_papers` tool: every past paper on the shelf, at once.

The cards are loaded before the agent runs (one database read, see
`exams.store.load_cards`) and bound for the run, so the tool itself does no
I/O: it filters and formats what is already there. That keeps it usable from
the thread a sync tool runs on, and costs nothing on a run that never calls it.

Its output is cited as `[source: exam-papers]`, recorded like the graph's own
labels so citation checks accept it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from langchain_core.tools import StructuredTool

from graphrag.agent.prompts import wrap_untrusted
from graphrag.agent.tools import record_label
from graphrag.core.sanitize import sanitize_untrusted

EXAM_LABEL = "exam-papers"
MAX_CHARS = 14_000

_CARDS: ContextVar[list[dict] | None] = ContextVar("graphrag_exam_cards", default=None)


@contextmanager
def use_exam_cards(cards: list[dict] | None) -> Iterator[None]:
    token = _CARDS.set(cards)
    try:
        yield
    finally:
        _CARDS.reset(token)


def _matches(card: dict, wanted: str) -> bool:
    if not wanted:
        return True
    hay = " ".join(
        str(card.get(k) or "") for k in ("lecturer", "course", "year", "term", "kind", "file")
    ).lower()
    return all(word in hay for word in wanted.lower().split())


def _paper(card: dict) -> str:
    head = " · ".join(
        part for part in (
            card.get("course") or "course not named",
            card.get("lecturer") or "lecturer not named",
            " ".join(p for p in (card.get("term"), card.get("year")) if p) or "year not given",
            card.get("kind") or "",
            f"{card['total_marks']} marks" if card.get("total_marks") else "",
            card.get("duration") or "",
        ) if part
    )
    lines = [f"## {card.get('file') or 'paper'}", head]
    for q in card.get("questions") or []:
        marks = f" [{q['marks']}]" if q.get("marks") is not None else ""
        lines.append(
            f"- Q{q.get('number') or '?'} ({q.get('format') or 'other'}; "
            f"{q.get('topic') or 'topic?'}){marks}: {q.get('gist') or ''}"
        )
    return "\n".join(lines)


def _summary(cards: list[dict]) -> str:
    """Counts the agent would otherwise have to tally itself, and get wrong."""
    by_lecturer = Counter(c.get("lecturer") or "lecturer not named" for c in cards)
    topics: Counter[str] = Counter()
    formats: Counter[str] = Counter()
    for card in cards:
        seen: set[str] = set()
        for q in card.get("questions") or []:
            formats[q.get("format") or "other"] += 1
            topic = (q.get("topic") or "").strip().lower()
            if topic and topic not in seen:
                seen.add(topic)
                topics[topic] += 1
    lines = [
        f"{len(cards)} paper(s). By lecturer: "
        + ", ".join(f"{name} ({n})" for name, n in by_lecturer.most_common()),
        "Question formats: " + ", ".join(f"{f} {n}" for f, n in formats.most_common()),
    ]
    if topics:
        lines.append(
            "Topics, by how many papers ask about them: "
            + ", ".join(f"{t} ({n})" for t, n in topics.most_common(25))
        )
    return "\n".join(lines)


def papers_overview(cards: list[dict], limit: int = MAX_CHARS) -> str:
    """Every paper with its questions, after the counts across them."""
    body = _summary(cards) + "\n\n" + "\n\n".join(_paper(c) for c in cards)
    if len(body) > limit:
        body = (
            body[:limit].rsplit("\n", 1)[0]
            + "\n…(more papers not shown; ask for one lecturer or course)"
        )
    return body


def exam_papers_text(lecturer_or_course: str = "") -> str:
    cards = _CARDS.get()
    if cards is None:
        return "Past papers are not available on this run."
    if not cards:
        return (
            "No past exam papers have been read on this shelf yet. They are read when "
            "uploaded to a shelf in exam mode; papers added before that are read with "
            "Read papers added earlier, in the shelf's Documents panel."
        )
    wanted = sanitize_untrusted(lecturer_or_course or "", 120).strip()
    matched = [c for c in cards if _matches(c, wanted)]
    chosen = matched or cards
    note = (
        f'No paper matched "{wanted}", so all papers are shown.\n'
        if wanted and not matched else ""
    )
    body = note + papers_overview(chosen, MAX_CHARS - len(note))
    record_label(EXAM_LABEL, body)
    return f"[source: {EXAM_LABEL}]\n" + wrap_untrusted(EXAM_LABEL, body)


def exam_papers(lecturer_or_course: str = "") -> str:
    """The past exam papers on this shelf: for each, its course, lecturer, year,
    type and every question (format, topic, marks), plus counts by lecturer,
    format and topic. Pass a lecturer or course name to see only theirs, or
    nothing for all. Use it first for any question about exam patterns,
    predictions or mock exams."""
    return exam_papers_text(lecturer_or_course)


def exam_tool() -> StructuredTool:
    return StructuredTool.from_function(exam_papers)


__all__ = ["EXAM_LABEL", "exam_papers_text", "exam_tool", "papers_overview", "use_exam_cards"]
