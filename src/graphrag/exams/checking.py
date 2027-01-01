"""The second examiner: can the question be solved as printed, and is its marking
scheme right?

Ask a model that and it says yes. Shown a marking scheme with a mistake in it,
it signs it off, however long it thinks. It did so even with the right result of
somebody else next to it: "colleague: 24 V, scheme: 20 V, scheme right". So that
question is never put. The work is cut into steps that a model does reliably,
and the program draws the conclusions:

1. A colleague solves the question without seeing the scheme.
2. The second examiner sets the two results side by side and says where they
   differ, not who is right.
3. Where they differ, a third examiner works those parts out from the question
   and the course, given both results and not told whose they are. Twice, with
   the two the other way round, and only what comes out both times counts.
4. What turned out to be wrong goes back as a list, with the colleague's working
   where the colleague was right, to the model that writes the questions. It puts
   them right, and the results are compared once more.

A colleague who finds the question itself at fault (the text and the figure say
different things) is nearly always right, and then there is nothing to compare
yet: the question is put right first and solved again.

A question on which the examiners cannot agree is not clear enough to print:
it is written again (`exams.paper`), and so is one that they do not get to the
end of. So is every question that is only ticked and to which the colleague
finds another answer, or a second one: a new one costs less than finding out
who was wrong.

What a program can see by itself (a figure that cannot be drawn, a scheme that
thinks aloud) joins that list without anybody asked. Marks it simply adds up
(`exams.draft.settle_marks`), and the values it worked out from a figure have
the last word over any ruling.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from graphrag.core.logging import get_logger
from graphrag.exams import prompts
from graphrag.exams.arithmetic import (
    Amount,
    amounts,
    doubtful,
    same_amounts,
    same_but_rounded,
)
from graphrag.exams.draft import (
    LETTERED,
    Written,
    asked,
    blocks,
    faults,
    missing,
    scheme,
    typed,
    untidy,
    worth,
)
from graphrag.exams.examiner import PASSAGE_CHARS, Examiner, envelope
from graphrag.exams.figures import Figure, figures
from graphrag.exams.prompts import KINDS, fill

log = get_logger(__name__)

# Whoever is asked to look for faults finds one every time, so after two looks
# only the results are compared.
_LOOKS = 4
_FOR_FAULTS = 2
_FAULTS_CHARS = 1500

T = TypeVar("T")


@dataclass(frozen=True)
class Decided:
    """A part in which two results differed, and what came of it."""

    results: str  # both of them, in the second examiner's words
    right: str  # what the marking scheme should have, "" when it was right


# -- reading the replies ----------------------------------------------------------------


@dataclass(frozen=True)
class Compared:
    """What the second examiner found."""

    differ: dict[str, tuple[str, str]]  # part -> the colleague's result, the scheme's
    faults: str  # anything else that is wrong, in the examiner's words


_ROW = re.compile(
    r"^(.*?)\|\s*colleague\s*:\s*(.*?)\s*\|\s*scheme\s*:\s*(.*)\|([^|]*)$", re.IGNORECASE
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_RULED = re.compile(
    r"^([^|]*)\|(?:(.*)\|)?\W*(first|second|both|neither|unclear)\b[^|]*$", re.IGNORECASE
)
# "(b) | first | first" gives no result, and "right is first" says nothing to
# whoever has to put it right.
_WHOSE = re.compile(r"^(?:first|second|both|neither|unclear)\b\W*", re.IGNORECASE)


def _label(part: str) -> str:
    """"(a)", "a)" and "Part (a)" are one part."""
    return re.sub(r"[\W_]|part", "", part.lower())


def _apart(colleague: str, ours: str, verdict: str) -> bool:
    """Whether two results differ: what the examiner says, unless the numbers
    say otherwise. 24 V and 20 V cannot be explained into the same, and 220.5 µF
    is 220.6 µF."""
    if same_but_rounded(colleague, ours):
        return False
    said_so = re.search(r"\bdiffer|\bnot\b", verdict, re.IGNORECASE)
    return bool(said_so) or same_amounts(colleague, ours, within=0.03) is False


def read_comparison(reply: str) -> Compared | None:
    """None for a reply that compares nothing: cut off, or in a form of its own."""
    rows = [
        row for line in "\n".join(blocks(reply, "comparison")).split("\n")
        if (row := _ROW.match(line.strip()))
    ]
    if not rows:
        return None
    differ: dict[str, tuple[str, str]] = {}
    for row in rows:
        part, colleague, ours, verdict = (text.strip(" *") for text in row.groups())
        if _apart(colleague, ours, verdict):
            before = differ.get(part)  # a part may take two lines
            differ[part] = (
                (f"{before[0]}; {colleague}", f"{before[1]}; {ours}") if before
                else (colleague, ours)
            )
    said = "\n".join(blocks(reply, "faults")).strip()[:_FAULTS_CHARS]
    nothing = re.sub(r"[\W_]", "", said).lower() in ("", "none", "nothing")
    return Compared(differ, "" if nothing else said)


def read_ruling(reply: str) -> dict[str, tuple[str, str]]:
    """Part -> the right result, and whose it is: first, second, both or
    neither; or what is wrong with the question, and "unclear"."""
    ruled = {}
    for line in "\n".join(blocks(reply, "ruling")).split("\n"):
        row = _RULED.match(line.strip())
        if row:
            part, result, whose = ((text or "").strip(" *") for text in row.groups())
            ruled[_label(part)] = (_WHOSE.sub("", result), whose.lower())
    return ruled


def _side(result: str, whose: str, first: str, second: str) -> str:
    """Whose result is right: what the ruling says, unless the number it came
    to says otherwise."""
    fits = (same_amounts(result, first, 0.03), same_amounts(result, second, 0.03))
    if whose == "unclear" or None in fits or fits == (True, True):
        return whose
    if True in fits:
        return "first" if fits[0] else "second"
    return whose if whose == "both" else "neither"


def _evidence(one: str, other: str, facts: str) -> list[tuple[Amount, bool]]:
    """The values of a result that the other one does not share, where a program
    worked out values of that kind from the figure: is it one of them?"""
    known, shared = amounts(facts), amounts(other)
    return [
        (a, any(Amount(abs(a.value), a.unit, "").near(k) for k in known))
        for a in amounts(one)
        if a.unit and any(k.unit == a.unit for k in known) and not any(a.near(b) for b in shared)
    ]


def borne_out(colleague: str, ours: str, facts: str) -> str:
    """Whose result the computed values bear out: "colleague", "scheme", or ""
    when they do not tell the two apart."""
    theirs = [known for _, known in _evidence(colleague, ours, facts)]
    mine = [known for _, known in _evidence(ours, colleague, facts)]
    if theirs and all(theirs) and mine and not all(mine):
        return "colleague"
    if mine and all(mine) and theirs and not all(theirs):
        return "scheme"
    return ""


def _settled(verdicts: set[str], evidence: str) -> str:
    """One verdict out of two rulings and what the figure says: "scheme",
    "colleague" or "unclear". "" when it is not settled."""
    if "unclear" in verdicts:
        return "unclear"
    if len(verdicts) > 1 or "neither" in verdicts:
        return ""
    [verdict] = verdicts
    return "" if evidence and evidence != verdict else verdict


def _not_in_dispute(found: str, disputes: Mapping[str, str]) -> str:
    """The faults, without those about a result in dispute (part -> the two
    results). Which of them is right is for the ruling to say, not for whoever
    noticed the difference. A fault in such a part that names neither result is
    about something else: a point of its graph, a unit in its working."""

    def about(line: str, part: str, results: str) -> bool:
        # A question without parts has one result, and all of it is about that.
        if part and not re.search(rf"\({part}\)|\bpart {part}\b", line, re.IGNORECASE):
            return False
        numbers = set(_NUMBER.findall(results))
        return not numbers or not numbers.isdisjoint(_NUMBER.findall(line))

    return "\n".join(
        line for line in found.split("\n")
        if not any(about(line, part, results) for part, results in disputes.items())
    ).strip()


_JUDGED = re.compile(
    r"^\W*(?:option\s+)?([A-H])\b.*?\b(right|wrong|correct|incorrect)\b", re.IGNORECASE
)


def _right_options(results: str) -> list[str]:
    """The options that whoever solved the question calls right: each has a line
    of its own. Or the one letter that was given instead."""
    judged = [m.groups() for line in results.split("\n") if (m := _JUDGED.match(line.strip()))]
    if judged:
        return [letter.upper() for letter, said in judged if said.lower() in ("right", "correct")]
    return re.findall(r"\b([A-H])\b", results)[:1]


def _said(reply: str, name: str) -> str:
    """One block of a reply on one line, "" when it says there is nothing."""
    said = " ".join(" ".join(blocks(reply, name)).split())
    return "" if re.sub(r"\W", "", said).lower() == "none" else said


# -- the check ------------------------------------------------------------------------------


def _marks(draft: Written) -> str:
    marks = worth(draft)
    return f"{marks:g} mark{'' if marks == 1 else 's'}"


def _undrawable(drawn: Sequence[Figure], where: str) -> list[str]:
    """What is wrong with the figures, in the words the corrector is given."""
    problems = [p for figure in drawn for p in figure.problems]
    if not problems:
        return []
    guides = dict.fromkeys(prompts.FIGURE_GUIDES[f.name] for f in drawn if f.problems)
    return [fill(
        prompts.BROKEN_FIGURE, problems="\n".join(f"- {p}" for p in problems),
        guide="\n".join(guides), where=where,
    )]


def _facts(drawn: Sequence[Figure]) -> str:
    return prompts.computed("\n\n".join(f.facts for f in drawn if f.facts))


def _badly_put(draft: Written) -> list[str]:
    """What is wrong with how it is written, whatever its results are."""
    return [
        *_undrawable(figures(draft.solution), "the marking scheme"),
        *([prompts.UNTIDY] if untidy(draft.solution) else []),
        *([prompts.TYPED] if typed(draft.question) or typed(draft.solution) else []),
    ]


class _Unavailable(Exception):
    """There was nobody to ask. That is not the question's fault."""


class SecondExaminer:
    """Checks one question at a time, and puts it right."""

    def __init__(self, desk: Examiner, llm: Any) -> None:
        self._desk = desk
        self._llm = llm

    async def check(self, draft: Written) -> bool:
        """Have the question solved again, and put right what is wrong with it.
        Whether anything changed; the draft then says whether it came out
        `checked`, or why not."""
        before = draft.question, draft.solution
        try:
            await (self._put_right if KINDS[draft.plan.kind].written else self._confirm)(draft)
            draft.unfinished = not draft.checked and not draft.disputed
        except _Unavailable:
            pass
        return before != (draft.question, draft.solution)

    async def _put_right(self, draft: Written) -> None:
        """Solve, compare and correct until nothing is wrong any more."""
        solved: str | None = None  # the colleague's work on the question as it stands
        heard: set[str] = set()  # faults of the question, each put right once
        ruled: dict[str, Decided] = {}  # part -> what was decided about it
        for look in range(_LOOKS):
            if look > 1 and self._desk.spent:
                return
            last, for_faults = look == _LOOKS - 1, look < _FOR_FAULTS
            drawn = figures(draft.question)
            facts, wrong = _facts(drawn), _undrawable(drawn, "the question")
            if not wrong:  # else there is nothing to solve yet
                solved = solved or await self._colleague(draft, facts)
                if not solved:
                    return
                fault = _said(solved, "fault")
                if fault and fault not in heard and not last:
                    heard.add(fault)
                    wrong = [fill(prompts.QUESTION_AT_FAULT, fault=fault)]
                else:
                    found = await self._compare(draft, solved, facts, ruled, for_faults)
                    if found is None:
                        return
                    wrong = found
            draft.checked = not wrong
            if for_faults:
                wrong += _badly_put(draft)
            if not wrong:
                return
            better = await self._correct(draft, facts, wrong)
            if better is None:
                return
            question, solution = better
            if question.split() != draft.question.split():  # another one, to be solved again
                draft.question, solved = question, None
                ruled.clear()
            elif draft.disputed:  # it was not clear, and still is not
                return
            draft.solution, draft.disputed = solution, ""
            draft.checked = False  # until it has been looked at again

    async def _confirm(self, draft: Written) -> None:
        """Whether the colleague comes to the answer of a question that is only
        ticked. It is then checked, and in dispute when not."""
        drawn = figures(draft.question)
        problems = "; ".join(p for figure in drawn for p in figure.problems)
        if problems:
            draft.disputed = f"the figure cannot be drawn: {problems}"
            return
        facts = _facts(drawn)
        solved = await self._colleague(draft, facts)
        if not solved:
            return
        ours, theirs = draft.solution.split("\n")[0], _said(solved, "results")
        if draft.plan.kind in LETTERED:
            right = _right_options("\n".join(blocks(solved, "results")))
            ours = re.sub(r"^\W*([A-H])\b.*", r"\1", ours)
            theirs = " and ".join(right) or "none of them"
            same, fault = right == [ours], _said(solved, "fault")
        else:
            compared = await self._set_beside(draft, solved, facts)
            if compared is None:
                return
            same, fault = not compared.differ, compared.faults
        draft.checked = same and not fault
        if not draft.checked:
            answers = "" if same else f"the solution says {ours[:120]}, and who solved it {theirs}"
            draft.disputed = ". ".join(filter(None, (answers, fault)))

    async def _ask(
        self, what: str, system: str, user: str, read: Callable[[str], T | None],
        thinking: bool = True,
    ) -> T | None:
        """What `read` finds in the reply, or None when the work was not
        finished. The second examiner thinks before it answers, and now and then
        until there is no room left for the answer. The model that writes the
        questions does not, so it is asked next. It is asked first for work that
        takes no thinking, and alone once the paper has used its tokens."""
        both = (self._llm, None) if thinking else (None, self._llm)
        for llm in (None,) if self._desk.spent else both:
            try:
                found = read(await self._desk.ask(system, user, llm))
            except Exception as exc:
                log.warning("paper_check_failed", step=what, error=str(exc)[:200])
                raise _Unavailable from exc
            if found:
                return found
            log.warning("paper_check_unread", step=what)
        return None

    async def _colleague(self, draft: Written, facts: str) -> str | None:
        """The question solved by someone who has not seen its solution."""
        return await self._ask(
            "solve", prompts.SOLVE_SYSTEM,
            f"This question is worth {_marks(draft)}.\n\n{draft.question}\n{facts}",
            lambda reply: reply if blocks(reply, "results") else None,
        )

    async def _set_beside(self, draft: Written, solved: str, facts: str) -> Compared | None:
        """The colleague's work and the scheme, compared."""
        doubts = doubtful(draft.solution)
        return await self._ask("compare", prompts.COMPARE_SYSTEM, fill(
            prompts.COMPARE_USER, marks=_marks(draft), question=draft.question, facts=facts,
            solution=draft.solution, colleague=solved,
            notes=fill(prompts.DOUBTS, doubts="\n".join(f"- {d}" for d in doubts))
            if doubts else "",
        ), read_comparison)

    async def _compare(
        self, draft: Written, solved: str, facts: str, ruled: dict[str, Decided], for_faults: bool
    ) -> list[str] | None:
        """What has to be put right, in the words the corrector is given. None
        when it could not be found out."""
        compared = await self._set_beside(draft, solved, facts)
        if compared is None:
            return None
        new = {p: both for p, both in compared.differ.items() if _label(p) not in ruled}
        unclear: list[str] = []
        if new:
            decided = await self._rule(draft, new, facts)
            if decided is None:
                return None
            right, unclear = decided
            ruled |= {
                _label(p): Decided(" ".join(both), right.get(p, "")) for p, both in new.items()
            }
        wrong = [
            f"- {part}: right is {was.right}. The marking scheme has {ours}."
            for part, (_, ours) in compared.differ.items() if (was := ruled[_label(part)]).right
        ]
        # A part found wrong in an earlier look has been corrected since, and what
        # is said about it now is about the correction.
        here = {_label(part) for part in new}
        disputes = {p: was.results for p, was in ruled.items() if p in here or not was.right}
        other = _not_in_dispute(compared.faults, disputes) if for_faults else ""
        working = "\n".join(blocks(solved, "working"))
        return [
            *([fill(prompts.WRONG_RESULTS, results="\n".join(wrong))] if wrong else []),
            *([fill(prompts.ITS_WORKING, working=working)] if wrong and working else []),
            *([fill(prompts.UNCLEAR, parts="\n".join(unclear))] if unclear else []),
            *([fill(prompts.FOUND_FAULTS, faults=other)] if other else []),
        ]

    async def _rule(
        self, draft: Written, differ: dict[str, tuple[str, str]], facts: str
    ) -> tuple[dict[str, str], list[str]] | None:
        """Who is right in the parts where the two results differ: part -> the
        right result where the scheme is wrong, and a line for each part that is
        not clear. None when it was not settled, and the question is in
        dispute."""
        rulings = await asyncio.gather(*(
            self._ruling(draft, differ, facts, swapped) for swapped in (False, True)
        ))
        right: dict[str, str] = {}
        unclear, unsettled = [], []
        for part, (colleague, ours) in differ.items():
            said = [ruling[part] for ruling in rulings if ruling]
            if len(said) < len(rulings):
                return None
            verdict = _settled({whose for whose, _ in said}, borne_out(colleague, ours, facts))
            result = next((text for whose, text in said if whose == verdict and text), "")
            if not verdict:
                unsettled.append(f"- {part}: {colleague}, or {ours}")
            elif verdict == "unclear":
                unclear.append(f"- {part}: {result or 'it can be read in two ways'}")
            elif verdict == "colleague":
                right[part] = result or colleague
        log.info(
            "paper_results_ruled", parts=len(differ), scheme_wrong=len(right),
            unclear=len(unclear), unsettled=len(unsettled),
        )
        draft.disputed = "\n".join([*unsettled, *unclear])
        return None if unsettled else (right, unclear)

    async def _ruling(
        self, draft: Written, differ: dict[str, tuple[str, str]], facts: str, swapped: bool
    ) -> dict[str, tuple[str, str]] | None:
        """Part -> whose result is right ("scheme", "colleague", "neither" or
        "unclear") and what it is, from somebody who is not told whose is whose."""
        sides = {part: both[::-1] if swapped else both for part, both in differ.items()}
        lines = []
        for part, (first, second) in sides.items():
            lines.append(f"{part} | first: {first} | second: {second}")
            seen = [
                f"{amount.written} ({name}) is {'' if known else 'not '}one of the computed values"
                for name, one, other in (("first", first, second), ("second", second, first))
                for amount, known in _evidence(one, other, facts)
            ]
            if seen:
                lines.append(f"    {'; '.join(seen)}.")
        ruling = await self._ask("rule", prompts.RULE_SYSTEM, fill(
            prompts.RULE_USER, marks=_marks(draft), question=draft.question, facts=facts,
            passages="\n".join(envelope(c, PASSAGE_CHARS) for c in draft.passages[:4])
            or "(no passage was found)",
            results="\n".join(lines),
        ), read_ruling)
        if ruling is None:
            return None
        if len(ruling) == len(sides) == 1:  # one part, whatever it was called
            ruling = dict(zip(map(_label, sides), ruling.values(), strict=True))
        whose_is = {"first": "colleague", "second": "scheme", "both": "scheme"}
        if swapped:
            whose_is |= {"first": "scheme", "second": "colleague"}
        ruled = {}
        for part, (first, second) in sides.items():
            result, whose = ruling.get(_label(part), ("", "neither"))
            whose = _side(result, whose, first, second)
            ruled[part] = (whose_is.get(whose, whose), result)
        return ruled

    async def _correct(
        self, draft: Written, facts: str, wrong: Sequence[str]
    ) -> tuple[str, str] | None:
        """The question and its scheme with everything in `wrong` put right, or
        None when what came back cannot take their place. What is right is known
        by now and only has to be written out. Left to think, the second examiner
        solved it all once more, and ran out of room one time in four."""

        def read(reply: str) -> tuple[str, str] | None:
            solutions = [scheme(s) for s in blocks(reply, "solution")]
            # A correction that lost most of the scheme is a comment on it.
            if not solutions or (
                not untidy(draft.solution) and len(solutions[-1]) < 0.4 * len(draft.solution)
            ):
                return None
            changed = [q for q in map(asked, blocks(reply, "question")) if q]
            question, kind = changed[-1] if changed else draft.question, draft.plan.kind
            lost = missing(kind, question, solutions[-1])
            if faults(kind, question, solutions[-1]) or (
                lost and not missing(kind, draft.question, draft.solution)
            ):
                return None
            return question, solutions[-1]

        return await self._ask("correct", prompts.CORRECT_SYSTEM, fill(
            prompts.CORRECT_USER, marks=_marks(draft), question=draft.question, facts=facts,
            solution=draft.solution, wrong="\n\n".join(wrong),
        ), read, thinking=False)


__all__ = [
    "Compared",
    "SecondExaminer",
    "borne_out",
    "read_comparison",
    "read_ruling",
]
