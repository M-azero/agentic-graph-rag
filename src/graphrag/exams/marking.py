"""Marking a student's answers to the practice questions of this conversation.

Each question was printed with its marking scheme, so the marker needs no search
and claims nothing new: it compares what was written with the scheme, part by
part, and gives method marks the way a lecturer does. A ticked answer is marked
by a program, since there is nothing to judge about a letter. Written answers go
to the model a few questions at a time, side by side, and the marks it gives are
held to what each question is worth and added up here.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from graphrag.agent.review.citations import source_key
from graphrag.core.logging import get_logger
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.exams import prompts
from graphrag.exams.arithmetic import doubtful
from graphrag.exams.examiner import Examiner
from graphrag.exams.figures import worked_out
from graphrag.exams.layout import PaperQuestion, questions
from graphrag.exams.prompts import fill
from graphrag.trace import step
from graphrag.trace import steps as trace_steps

log = get_logger(__name__)

_TOGETHER = 3  # written questions marked in one call
_NAMED = 4  # questions left open that are listed one by one
_MAX_ANSWERS_CHARS = 12_000

_TOPIC_LINE = re.compile(r"^\s*(?:\*\*)?Topic:.*\Z", re.IGNORECASE | re.MULTILINE | re.DOTALL)
_SOURCE = re.compile(r"\[source:\s*[^\]\n]+\]")
_OPTION = re.compile(r"^\s*(?:[-*]\s*)?\(?([A-H])[).][ \t]+(.+?)\s*$", re.MULTILINE)
_CHOICES = ("multiple choice", "true or false")

# "Q3:", "Question 3)", "السؤال 3" at the start of a line: that part answers it.
# "Q1 = C V" and "Q1 + Q2 = 4" are charges in a worked solution; "Q1 = B" is an
# answer.
_LABEL = re.compile(
    r"^[ \t]*(?:\*\*)?(?:Q(?:uestion)?|السؤال|سؤال|س)\.?[ \t]*(\d{1,3})\b[ \t]*(?:\*\*)?"
    r"(?![ \t]*[+*/×·^<>≤≥≈]|[ \t]*[\-–—][ \t]*Q|"
    r"[ \t]*=(?![ \t]*\(?(?:[A-H]|true|false)\)?[ \t]*(?:[,;]|$)))"
    r"[ \t]*[:.)\-–—=]?[ \t]*(?:\*\*)?",
    re.IGNORECASE | re.MULTILINE,
)
# "1B", "2) true", "4 - c"
_PAIR = re.compile(
    r"(?<![\w.])(?:q\s*)?(\d{1,3})\s*[).:\-]?\s*\(?([a-h]|true|false)\)?(?!\w)", re.IGNORECASE
)


@dataclass
class Marked:
    """One question, marked. `marks` is None when it could not be."""

    question: PaperQuestion
    worth: float
    marks: float | None = None
    answered: bool = True
    short: str = ""
    earned: str = ""
    lost: str = ""


def split_answers(text: str) -> dict[int, str]:
    """What was written for each question, when the questions are labelled
    ("Q1: ..."). {} when they are not."""
    labels = list(_LABEL.finditer(text))
    found: dict[int, str] = {}
    for i, label in enumerate(labels):
        end = labels[i + 1].start() if i + 1 < len(labels) else len(text)
        number, body = int(label.group(1)), text[label.end():end].strip()
        found[number] = f"{found[number]}\n{body}".strip() if number in found else body
    return found


def _pairs(text: str) -> dict[int, str]:
    """ "1B, 2 True" -> {1: "b", 2: "true"}, for a message that is a list of
    answers. In a worked solution "3 A" is a current, not an answer to Q3."""
    found = list(_PAIR.finditer(text))
    covered = sum(len(m.group()) for m in found) / max(1, len(text.strip()))
    if covered < 0.5 and (len(text) > 300 or "=" in text):
        return {}
    return {int(m.group(1)): m.group(2).lower() for m in found}


def _choice(question: PaperQuestion, written: str) -> str:
    """The option somebody chose, as its letter; "" when that is not plain."""
    options = {letter: text.lower() for letter, text in _OPTION.findall(question.question)}
    said = written.strip().strip("*_ ").lower()
    letter = re.match(r"\(?([a-h])\)?(?=$|[\s.,:;)])", said)
    if letter and letter.group(1).upper() in options:
        return letter.group(1).upper()
    word = re.match(r"(true|false)\b", said)
    return next((k for k, v in options.items() if word and v.startswith(word.group(1))), "")


def _mark_choice(question: PaperQuestion, written: str, worth: float) -> Marked | None:
    """A ticked answer, marked without a model. None when it has to be read."""
    if question.kind.lower() not in _CHOICES:
        return None
    right = re.match(r"\W*([A-H])\b[.):]?\s*", question.solution)
    chosen = _choice(question, written)
    if not right or not chosen:
        return None
    why = _TOPIC_LINE.sub("", question.solution[right.end():]).strip()
    if chosen == right.group(1):
        return Marked(question, worth, worth, short=f"{chosen} is right", earned=why)
    return Marked(
        question, worth, 0, short=f"You chose {chosen}; it is {right.group(1)}", lost=why,
    )


def _inside(block: str, name: str) -> str:
    found = re.search(rf"<{name}>(.*?)</{name}>", block, re.DOTALL | re.IGNORECASE)
    return found.group(1).strip() if found else ""


def read_marks(reply: str, asked: Sequence[Marked]) -> list[Marked]:
    """The marks in a marker's reply, for the questions it was asked about,
    each held to between nothing and what its question is worth."""
    by_number = {item.question.number: item for item in asked}
    done: list[Marked] = []
    for number, block in re.findall(
        r"<q\s+n\s*=\s*[\"']?(\d{1,3})[\"']?\s*>(.*?)</q>", reply, re.DOTALL | re.IGNORECASE
    ):
        item = by_number.pop(int(number), None)
        given = re.search(r"\d+(?:\.\d+)?", _inside(block, "marks"))
        if item is None or given is None:
            continue
        marks = min(item.worth, round(2 * float(given.group())) / 2)
        short = " ".join(_inside(block, "short").replace("|", "/").split())[:140]
        done.append(Marked(
            item.question, item.worth, marks,
            answered=not (marks == 0 and short.lower().rstrip(".") == "not answered"),
            short=short, earned=_inside(block, "earned"), lost=_inside(block, "lost"),
        ))
    return done


class _Marker:
    def __init__(self, desk: Examiner) -> None:
        self._desk = desk
        self.failure: Exception | None = None

    async def mark(self, batch: list[Marked], answers: str) -> list[Marked]:
        """A few questions, asked about once more if the reply left any out."""
        done: list[Marked] = []
        numbers = [item.question.number for item in batch]
        with step(trace_steps.PAPER_MARK, questions=numbers) as s:
            for _ in range(2):
                left = [item for item in batch
                        if item.question.number not in {d.question.number for d in done}]
                if not left:
                    break
                try:
                    done += read_marks(await self._ask(left, answers), left)
                except Exception as exc:
                    log.warning("marking_failed", questions=numbers, error=str(exc)[:200])
                    self.failure = exc
            s.output(marks={d.question.number: d.marks for d in done})
        return done

    async def _ask(self, batch: list[Marked], answers: str) -> str:
        numbers = [str(item.question.number) for item in batch]
        user = fill(
            prompts.MARK_USER,
            questions="\n".join(
                fill(
                    prompts.MARK_ONE, number=item.question.number,
                    marks=f"{item.worth:g} mark{'' if item.worth == 1 else 's'}",
                    question=item.question.question,
                    facts=prompts.computed(worked_out(item.question.question)),
                    solution=_TOPIC_LINE.sub("", item.question.solution).strip(),
                )
                for item in batch
            ),
            answers=answers, numbers=", ".join(numbers), plural="" if len(numbers) == 1 else "s",
        )
        doubts = doubtful(answers)
        if doubts:
            user += fill(prompts.STUDENT_DOUBTS, doubts="\n".join(f"- {d}" for d in doubts))
        return await self._desk.ask(prompts.MARK_SYSTEM, user)


async def mark_answers(
    paper: str,
    answers: str,
    *,
    llm: Any,
    sources: Sequence[RetrievedChunk] = (),
    meter: Any = None,
    at_once: int = 4,
    timeout_s: float = 120.0,
) -> QueryResult:
    """`answers` marked against the schemes printed with `paper`. `sources` are
    the passages the paper was written from, to point back to."""
    asked = questions(paper)
    if not asked:
        raise ValueError("there are no practice questions to mark")
    text = re.sub(
        r"</?student>", "", sanitize_untrusted(answers, _MAX_ANSWERS_CHARS), flags=re.IGNORECASE
    ).strip()
    labelled = {n: body for n, body in split_answers(text).items() if body}
    pairs = {} if labelled else _pairs(text)

    marked: dict[int, Marked] = {}
    to_read: list[Marked] = []
    for question in asked:
        blank = Marked(question, question.marks or 1, 0, answered=False, short="Not answered")
        written = labelled.get(question.number) or pairs.get(question.number, "")
        by_program = _mark_choice(question, written, blank.worth) if written else None
        if by_program is not None:
            marked[question.number] = by_program
        elif labelled and not written:
            marked[question.number] = blank
        else:
            to_read.append(blank)
    by_letter = {n: item.marks for n, item in marked.items() if item.answered}
    if by_letter:  # no model needed, and still a stage of the work
        with step(trace_steps.PAPER_MARK, questions=list(by_letter)) as s:
            s.output(marks=by_letter)

    marker = _Marker(Examiner(llm, meter=meter, at_once=at_once, timeout_s=timeout_s))
    batches = [to_read[i:i + _TOGETHER] for i in range(0, len(to_read), _TOGETHER)]

    def written_for(batch: list[Marked]) -> str:
        if not labelled:
            return text
        return "\n\n".join(
            f"Q{i.question.number}: {labelled[i.question.number]}" for i in batch
        )

    for done in await asyncio.gather(*(marker.mark(b, written_for(b)) for b in batches)):
        marked.update({item.question.number: item for item in done})
    for item in to_read:  # asked twice, and still no mark
        marked.setdefault(item.question.number, Marked(item.question, item.worth, None))
    unread = any(item.marks is None for item in marked.values())
    if unread and not any(item.marks is not None and item.answered for item in marked.values()):
        # Not "I found no answers": there were some, and nobody could read them.
        raise marker.failure or RuntimeError("the answers could not be marked")

    ordered = [marked[q.number] for q in asked]
    answer = report(ordered)
    tokens_in, tokens_out = meter.totals if meter is not None else (0, 0)
    return QueryResult(
        answer=answer, sources=[c for c in sources if source_key(c.source) in answer],
        input_tokens=tokens_in, output_tokens=tokens_out,
    )


def _of(item: Marked) -> str:
    return f"{item.marks:g} of {item.worth:g}"


def _names(items: Sequence[Marked]) -> str:
    return ", ".join(f"Q{i.question.number}" for i in items)


def report(items: Sequence[Marked]) -> str:
    """What the student reads: the total, one line a question, then what each
    answer earned and lost, then what to revise."""
    done = [i for i in items if i.marks is not None and i.answered]
    blank = [i for i in items if i.marks is not None and not i.answered]
    failed = [i for i in items if i.marks is None]
    if not done and blank:
        return (
            f"I found no answers to {_names(blank)} in your message. Write the question number "
            "before each answer, like this: `Q1: your working`, and I'll mark them."
        )
    got, worth = sum(i.marks or 0 for i in done), sum(i.worth for i in done)
    lines = [f"# {got:g} of {worth:g} marks", ""]
    said = []
    if len(done) > 1:
        said.append(f"That is {round(100 * got / worth)}%" + (
            " of the questions you answered." if blank or failed else "."
        ))
    if blank:
        left = sum(i.worth for i in blank)
        said.append(
            f"Not answered yet: {_names(blank)}, worth {left:g} more." if len(blank) <= _NAMED
            else f"{len(blank)} questions are not answered yet, worth {left:g} more."
        )
    if failed:
        said.append(f"I could not mark {_names(failed)} this time, so send that part again.")
    if said:
        lines += [" ".join(said), ""]
    lines += ["| Question | Marks | In short |", "|---|---|---|"]
    for item in done:
        kind = f" · {item.question.kind}" if item.question.kind else ""
        lines.append(f"| {item.question.number}{kind} | {_of(item)} | {item.short} |")
    for item in done:
        if not (item.earned or item.lost):
            continue
        lines += ["", f"### Question {item.question.number}: {_of(item)}"]
        if item.earned:
            lines += ["", item.earned]
        if item.lost:
            lines += ["", f"**To improve:** {item.lost}" if item.earned else item.lost]
    return "\n".join(lines + _to_revise(done))


def _to_revise(done: Sequence[Marked]) -> list[str]:
    """The topics that lost the most marks, with the passages that teach them."""
    weak = sorted(
        (i for i in done if (i.marks or 0) < 0.75 * i.worth and i.question.topic),
        key=lambda i: (i.marks or 0) - i.worth,
    )[:3]
    if not weak:
        return []
    lines = ["", "## What to revise next", ""]
    for n, item in enumerate(weak, 1):
        cited = list(dict.fromkeys(_SOURCE.findall(item.question.solution)))[:2]
        lines.append(" ".join([f"{n}. {item.question.topic} (Q{item.question.number})", *cited]))
    return [*lines, "", f"To practise the first one again, send `/solve {weak[0].question.topic}`."]


__all__ = ["Marked", "mark_answers", "read_marks", "report", "split_answers"]
