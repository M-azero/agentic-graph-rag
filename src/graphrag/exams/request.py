"""What somebody asked the examiners for. Plain data, so that reading a command
(`graphrag.study`) does not load the agent and the models behind them."""

from __future__ import annotations

from dataclasses import dataclass

from graphrag.core.types import RetrievedChunk

# The kinds of paper: a new paper in the series of the past ones, a test on the
# course, or a few problems with no paper round them.
MOCK, TEST, SOLVE = "mock", "test", "solve"

# How it is asked. Classical is written work: solve it on paper, show the steps.
CLASSICAL, PAST, MIXED, MCQ = "classical", "past", "mixed", "mcq"
STYLES = (CLASSICAL, PAST, MIXED, MCQ)

# The jobs that go round the agent (`graphrag.exams.jobs`).
PAPER, MARK, EXPLAIN = "paper", "mark", "explain"


@dataclass(frozen=True)
class PaperRequest:
    """A paper to write."""

    kind: str = MOCK
    topic: str = ""
    style: str = CLASSICAL
    difficulty: str = MIXED
    count: int | None = None
    minutes: int | None = None
    avoid: str = ""  # the practice questions they already have
    titles: tuple[str, ...] = ()  # of the papers this conversation already has


@dataclass(frozen=True)
class ExamJob:
    """One piece of exam work."""

    kind: str  # PAPER, MARK or EXPLAIN
    paper: PaperRequest | None = None
    text: str = ""  # what the student wrote, for the other two
    understood: str = ""  # the same as a question that stands on its own

    @property
    def searches_first(self) -> bool:
        """Whether the documents have to cover it. Answers to questions that
        were written from them do not."""
        return self.kind == PAPER


@dataclass(frozen=True)
class Practice:
    """The practice questions a message is about, as they were printed, and the
    passages they were written from."""

    text: str
    sources: tuple[RetrievedChunk, ...] = ()
    titles: tuple[str, ...] = ()  # of every set the conversation has


__all__ = [
    "CLASSICAL",
    "EXPLAIN",
    "MARK",
    "MCQ",
    "MIXED",
    "MOCK",
    "PAPER",
    "PAST",
    "SOLVE",
    "STYLES",
    "TEST",
    "ExamJob",
    "PaperRequest",
    "Practice",
]
