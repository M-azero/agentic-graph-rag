"""How a practice question is written down, and how to read one back.

    ### Q3 · Circuit · 12 marks
    The question, with its figure, its data and its parts.
    > **Answer:** The worked solution,
    >
    > over as many quoted lines as it needs.

Everything that writes practice questions writes this (the paper builder, the
quiz commands), and everything that handles them reads it: the chat page draws
cards and an exam sheet from it (`frontend/src/lib/study.ts` reads the same
layout), and the marker and the tutor take each marking scheme from it. Anywhere
else it is still plain Markdown a person can read.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

_HEADING = re.compile(r"^#{2,4}[ \t]*Q(\d{1,3})\b[ \t]*(?:[·.:\-–—|][ \t]*)?(.*)$", re.IGNORECASE)
_ANSWER = re.compile(
    r"^>[ \t]*\*\*[ \t]*(?:Answer|Model answer|Marking scheme)[ \t]*:?[ \t]*\*\*"
    r"[ \t]*:?[ \t]*(.*)$",
    re.IGNORECASE,
)
_MARKS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:marks?|points?|pts)\b", re.IGNORECASE)
_TOPIC = re.compile(r"^\s*(?:\*\*)?Topic:(?:\*\*)?\s*([^.\n]{2,120})", re.IGNORECASE | re.MULTILINE)
_FENCE = re.compile(r"^\s*>?\s*(`{3,}|~{3,})")
_BLOCK = re.compile(r"\s*(?:\||```|~~~|\$\$|[-*+]\s|\d+[.)]\s)")

# A question somebody names: "Q3", "question 3", "no. 3", "3b", "السؤال 3".
_NAMED = re.compile(
    r"(?:\bq(?:uestions?)?\.?\s*|\bno\.?\s*|\bnumber\s*|\bproblem\s*|السؤال\s*|سؤال\s*|س\s*)(\d{1,2})\b"
    r"|(?<![\w.])(\d{1,2})\s?\(?[a-h]\)?(?![\w.])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PaperQuestion:
    """One practice question, as it was written."""

    number: int
    kind: str
    marks: float | None
    question: str
    solution: str

    @property
    def topic(self) -> str:
        found = _TOPIC.search(self.solution)
        return found.group(1).strip() if found else ""


def quoted(solution: str) -> str:
    """A solution as the quoted block that follows its question. Every line is
    quoted, blank ones too: one bare line would end the quote, and the rest of
    the solution would show before it was asked for."""
    lines = _stepped((solution or "").strip().split("\n"))
    if _BLOCK.match(lines[0]):  # a table or a figure has to start its own line
        lines = ["", "", *lines]
    first, rest = lines[0], lines[1:]
    block = [f"> **Answer:** {first}" if first else "> **Answer:**"]
    block += [f"> {line}" if line else ">" for line in rest]
    return "\n".join(block)


def _stepped(lines: list[str]) -> list[str]:
    """A solution's steps, each kept on the line it was written on. Markdown
    runs lines that follow each other together, unless the first ends in two
    spaces. Code, tables, lists and formulas keep their own lines."""
    out: list[str] = []
    fence = formula = False
    for i, line in enumerate(lines):
        line = line.rstrip()
        if _FENCE.match(line):
            fence = not fence
        elif not fence:
            within = formula
            formula ^= line.count("$$") % 2 == 1
            after = lines[i + 1].strip() if i + 1 < len(lines) else ""
            plain = line and not _BLOCK.match(line) and not within and not formula
            if plain and after and not _BLOCK.match(after):
                line += "  "
        out.append(line)
    return out


def heading(number: int, kind: str, marks: float | None) -> str:
    parts = [f"### Q{number}", kind]
    if marks:
        parts.append(f"{marks:g} mark{'' if marks == 1 else 's'}")
    return " · ".join(p for p in parts if p)


def _split(text: str) -> tuple[list[str], list[int]]:
    """The lines, and where each question's heading is. Headings inside a code
    block are code."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    starts: list[int] = []
    fence = ""
    for i, line in enumerate(lines):
        mark = _FENCE.match(line)
        if mark:
            fence = "" if fence and mark.group(1).startswith(fence[:3]) else fence or mark.group(1)
            continue
        if not fence and _HEADING.match(line):
            starts.append(i)
    return lines, starts


def questions(text: str) -> list[PaperQuestion]:
    """The practice questions in an answer that carry a solution. [] when the
    text holds none."""
    lines, starts = _split(text)
    found: list[PaperQuestion] = []
    for k, start in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(lines)
        head = _HEADING.match(lines[start])
        assert head is not None
        body = lines[start + 1:end]
        at = next((i for i, line in enumerate(body) if _ANSWER.match(line)), None)
        if at is None:
            continue
        first = _ANSWER.match(body[at])
        assert first is not None
        solution = [first.group(1)]
        for line in body[at + 1:]:
            if not line.startswith(">"):
                break
            solution.append(re.sub(r"^>\s?", "", line))
        marks = _MARKS.search(head.group(2))
        labels = (p.strip() for p in re.split(r"[·|]", head.group(2)))
        kind = next((p for p in labels if p and not _MARKS.search(p)), "")
        found.append(PaperQuestion(
            number=int(head.group(1)),
            kind=kind,
            marks=float(marks.group(1)) if marks else None,
            question="\n".join(body[:at]).strip(),
            solution="\n".join(solution).strip(),
        ))
    return found


def is_practice(text: str) -> bool:
    """Whether an answer holds practice questions with their solutions."""
    return bool(questions(text))


def title(text: str) -> str:
    """The title of a paper or a set of problems, "" for one without."""
    found = re.search(r"^#[ \t]+(.+)$", text or "", re.MULTILINE)
    return found.group(1).strip() if found else ""


def _said(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def named_in(asked: str, sets: Sequence[str]) -> int:
    """Which of a conversation's sets of practice questions, newest first, a
    message is about: the one it names, by its title or some of its words, in
    its first line or in quotes. The newest when it names none."""
    first = re.sub(r"^\s*/[a-z]+\b", "", asked or "", flags=re.IGNORECASE).strip().split("\n")[0]
    names = [_said(n) for n in (first, *re.findall(r"[\"“]([^\"“”\n]{6,200})[\"”]", asked or ""))]
    names = [n for n in names if len(n) >= 6]
    for i, text in enumerate(sets):
        if _said(title(text)) in names:
            return i
    for i, text in enumerate(sets):
        if any(n in _said(text) for n in names):
            return i
    return 0


def named_questions(asked: str) -> set[int]:
    """The question numbers somebody's message names."""
    return {int(m.group(1) or m.group(2)) for m in _NAMED.finditer(asked or "")}


def outline(text: str) -> str:
    """Practice questions as one line each. A paper with its solutions runs to
    several thousand tokens, and a conversation's memory is sent again with
    every later answer: this is what is worth remembering of it."""
    lines = [title(text)] if title(text) else []
    for q in questions(text):
        prose = re.sub(r"(?ms)^[ \t]*```.*?^[ \t]*```[ \t]*$", " ", q.question)
        said = " ".join(prose.split())
        said = said if len(said) <= 200 else said[:200].rsplit(" ", 1)[0] + " …"
        lines.append(" · ".join(p for p in (f"Q{q.number}", q.kind, q.topic, said) if p))
    return "\n".join(lines)


__all__ = [
    "PaperQuestion",
    "heading",
    "is_practice",
    "named_in",
    "named_questions",
    "outline",
    "questions",
    "quoted",
    "title",
]
