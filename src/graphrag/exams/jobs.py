"""The exam work a message can ask for, and who does it.

Three jobs go round the agent, each to code of its own:

- write a paper or a few problems (`exams.paper`)
- mark the student's answers to them (`exams.marking`)
- explain one of them (`exams.tutor`)

A command names its job (/mock, /test, /solve, /mark). A plain message is
understood by the router ("make me an exam on circuits", "1B, 2 True", "explain
Q3"), and when the router is off or fails, by what can be read off the message.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from graphrag import study
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.exams.layout import is_practice, named_questions, outline, questions
from graphrag.exams.marking import mark_answers, split_answers
from graphrag.exams.paper import build_paper
from graphrag.exams.request import EXPLAIN, MARK, PAPER, ExamJob, PaperRequest, Practice
from graphrag.exams.tutor import explain

# What the router calls them (`agent/router.py`).
WANTS_PAPER, WANTS_PROBLEMS = "paper", "problems"
WANTS_MARKS, WANTS_HELP = "answers", "about"

NOTHING_TO_MARK = (
    "There are no practice questions in this conversation yet. Ask for some first, for example "
    "with `/solve` or `/mock`, then send me your answers here."
)
NO_ANSWERS = (
    "Write your answers after `/mark`, each after its question number, with your working:\n\n"
    "```\n/mark\nQ1: R = 2 + 4 = 6 Ω, so I = 12 / 6 = 2 A\nQ2: B\n```"
)


def read_off(asked: str, practice: Practice | None) -> str:
    """What a message wants with the practice questions, without a model: only
    what is plain from its form, "" otherwise."""
    if practice is None:
        return ""
    numbers = {q.number for q in questions(practice.text)}
    labelled = [n for n, body in split_answers(asked).items() if body]
    listed = re.fullmatch(
        r"(?:\s*(?:q\s*)?\d{1,3}\s*[).:\-]?\s*\(?(?:[a-h]|true|false)\)?\s*[,;\n]?)+",
        asked.strip(), re.IGNORECASE,
    )
    if listed or numbers.intersection(labelled):
        return WANTS_MARKS
    return WANTS_HELP if numbers & named_questions(asked) else ""


def job_for(
    wants: str, topic: str, asked: str, understood: str, practice: Practice | None,
    *, past_papers: bool,
) -> ExamJob | None:
    """The work a plain message asks for, None when it is an ordinary question.

    `wants` and `topic` are the router's (or `read_off`'s). A topic is written
    the way a command is typed, so it is read the same way."""
    if wants in (WANTS_PAPER, WANTS_PROBLEMS):
        name = "solve" if wants == WANTS_PROBLEMS else "mock" if past_papers else "test"
        subject, options = study.split_options(name, topic)
        return ExamJob(PAPER, paper=study.paper_request(name, subject, options))
    if practice is None:
        return None
    if wants == WANTS_MARKS:
        return ExamJob(MARK, text=asked)
    if wants == WANTS_HELP:
        return ExamJob(EXPLAIN, text=asked, understood=understood)
    return None


async def run_job(
    job: ExamJob,
    *,
    container: Any,
    service: Any,
    tenant_id: str,
    shelf: str,
    cards: Sequence[dict] | None,
    profile: dict | None,
    practice: Practice | None,
    history: Sequence[dict[str, str]],
    model: Any,
    meter: Any,
) -> QueryResult:
    """Do the work. `model` is the one the user picked or brought a key for,
    and then it does everything; otherwise the deployment's examiners do."""
    cfg = container.settings.exams
    # The chat page names a model with every question. When it is the
    # deployment's own, the examiners do the work: that same model, with the
    # room and the temperatures that exams need.
    if model is getattr(container, "llm", None):
        model = None
    checker = model or container.second_examiner_llm

    async def search(query: str, k: int) -> list[RetrievedChunk]:
        return await asyncio.to_thread(
            service.search, query, k, user_id=tenant_id, meter=meter, shelf=shelf
        )

    if job.kind == PAPER:
        request = job.paper or PaperRequest()
        if practice is not None:
            request = replace(request, avoid=practice.text, titles=practice.titles)
        return await build_paper(
            request, llm=model or container.examiner_llm, checker=checker, search=search,
            cards=cards, profile=profile, meter=meter, at_once=cfg.at_once,
            timeout_s=cfg.timeout_s, check=cfg.check, question_tokens=cfg.question_tokens,
        )
    if practice is None:
        return QueryResult(answer=NOTHING_TO_MARK)
    if job.kind == EXPLAIN:
        return await explain(
            job.text, practice.text, llm=checker, search=search, understood=job.understood,
            sources=practice.sources, history=history, meter=meter, timeout_s=cfg.timeout_s,
        )
    if not job.text.strip():
        return QueryResult(answer=NO_ANSWERS)
    return await mark_answers(
        practice.text, job.text, llm=checker, sources=practice.sources, meter=meter,
        at_once=cfg.at_once, timeout_s=cfg.timeout_s,
    )


def worth_remembering(answer: str) -> str:
    """What the agent's memory keeps of this work. Its memory is sent again
    with every later question, and a whole paper is several thousand tokens."""
    return outline(answer) if is_practice(answer) else answer


__all__ = [
    "NOTHING_TO_MARK",
    "NO_ANSWERS",
    "WANTS_HELP",
    "WANTS_MARKS",
    "WANTS_PAPER",
    "WANTS_PROBLEMS",
    "job_for",
    "read_off",
    "run_job",
    "worth_remembering",
]
