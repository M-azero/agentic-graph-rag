"""A new exam paper from a shelf: planned, written, solved a second time, printed.

Asking the agent for a mock exam gave ten multiple-choice questions. It could
hardly do better: its reply is cut at a few thousand tokens, every number in it
has to come from a passage, and ticking boxes is the easiest exam to write. So
a paper is made the way a real one is, in steps, each a model call of its own:

1. **Plan.** The chief examiner reads every past paper on the shelf and the
   course material, and decides the paper: which topics, for how many marks,
   and for each question the situation, what is given and what is to be found.
2. **Write.** Each question is written by itself, from the passages that teach
   its method, with a full marking scheme. Side by side, so a paper takes about
   as long as its longest question, and no reply is long enough to be cut. One
   that is only ticked is solved before its options are made: a model that
   starts from four numbers makes up a mistake for each of them.
3. **Check.** Each question is solved again by a colleague who has not seen the
   solution, and where the two differ a third examiner finds out who is right
   (`exams.checking`). What a program can work out (the circuit, the truth
   table, every sum) is worked out by a program and handed over, because that is
   where models slip.
4. **Print.** Numbering, marks and totals are added here, in code.

The methods come from the documents and are cited. The situations and numbers
are new, which is the point of a practice paper, and the paper says so. This is
the only answer in the app written that way, so it does not go through the
agent or its rules (`agent.prompts`), and the output guard screens it for harm
and personal data, not for numbers the documents do not contain.
"""

from __future__ import annotations

import asyncio
import random
import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from typing import Any

from graphrag.agent.live import ANSWER, active_channel
from graphrag.agent.prompts import wrap_untrusted
from graphrag.agent.review.citations import source_key
from graphrag.core.logging import get_logger
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.exams import layout, prompts
from graphrag.exams.checking import SecondExaminer
from graphrag.exams.draft import (
    ALOUD,
    Planned,
    Written,
    asked,
    blocks,
    faults,
    has_figure,
    missing,
    scheme,
    settle_marks,
    slips,
    tidy,
    typed,
    untidy,
    without_marks,
    worth,
)
from graphrag.exams.examiner import (
    PASSAGE_CHARS,
    Examiner,
    Search,
    cited,
    envelope,
    tagged,
    with_sources,
)
from graphrag.exams.extract import _json_object
from graphrag.exams.prompts import KINDS, LEVELS, fill
from graphrag.exams.request import CLASSICAL, MCQ, MIXED, MOCK, PAST, SOLVE, TEST, PaperRequest
from graphrag.exams.store import question_count
from graphrag.exams.tool import EXAM_LABEL, papers_overview
from graphrag.trace import step
from graphrag.trace import steps as trace_steps

log = get_logger(__name__)

WRITTEN = tuple(k for k, kind in KINDS.items() if kind.written)
TICKED = tuple(k for k, kind in KINDS.items() if not kind.written)

MAX_WRITTEN = 8  # questions with working, each three model calls or more
MAX_TICKED = 30
_TRIES = 3
_TICKED_SHARE = 0.25  # of what a question with working may cost
# What a question asks when the plan for it did not work out, or there is none.
_ANOTHER = (
    "A concrete situation with data in which the student has to use {topic}, in three parts from "
    "routine to demanding. Every result is a number or a short fact that can be worked out beyond "
    "doubt in a few lines."
)
_ANOTHER_SHORT = (
    "A small case with data on {topic}, with one result that can be worked out beyond doubt."
)
_UNFINISHED = (
    "An examiner who solved it did not get to the end: it has too much in it, or it is not clear "
    "what is given."
)
# Kinds of question that work on lists, keys or weights.
_WITH_LISTS = ("problem", "table", "network", "code", "design")
_OVERVIEW_CHARS = 700
_DISPUTED = (
    "**Not settled:** two examiners who solved this question got different results, so check "
    "this solution yourself."
)

# Somewhere for the situations to happen. The model answers almost the same way
# every time it is asked the same thing, so two papers on one topic would be one
# paper; a different place each time makes them different questions.
_SETTINGS = (
    "an electric car", "a hospital ward", "a solar farm", "a small bakery", "a football stadium",
    "a satellite", "a greenhouse", "a metro line", "a water-treatment plant", "a music studio",
    "a warehouse", "a mountain rescue team", "a school library", "an airport", "a wind turbine",
    "a fishing port", "a data centre", "a textile factory", "a coffee roaster", "a ski resort",
    "a suspension bridge", "a delivery company", "a museum", "a film set", "a power station",
    "a pharmacy", "a printing house", "a container ship", "a weather station", "a radio station",
)


@dataclass(frozen=True)
class Shape:
    questions: int
    marks: int
    minutes: int


@dataclass(frozen=True)
class Plan:
    title: str
    language: str
    questions: list[Planned]
    instructions: str = ""  # printed under the title, in the paper's language


# -- the shape of the paper ----------------------------------------------------------


def _as_minutes(duration: object) -> int | None:
    """"2 hours", "1h30", "90 min" -> minutes."""
    text = str(duration or "").lower().replace("½", ".5")
    hours = re.search(r"(\d+(?:\.\d+)?)\s*(?:h\b|hr|hour|ساع)", text)
    minutes = re.search(r"(\d+)\s*(?:m\b|min|دقيق)", text) or re.search(r"\dh\s*(\d{2})\b", text)
    total = (float(hours.group(1)) * 60 if hours else 0) + (int(minutes.group(1)) if minutes else 0)
    return int(total) if 10 <= total <= 600 else None


def _median(values: Sequence[float | None], low: float, high: float) -> float | None:
    kept = [v for v in values if v is not None and low <= v <= high]
    return statistics.median(kept) if kept else None


def shape_of(request: PaperRequest, cards: Sequence[dict]) -> Shape:
    """How many questions, marks and minutes: what was asked for, or else what
    the past papers have, or else an ordinary paper."""
    if request.kind == SOLVE:
        n = _clamp(request.count or 3, 1, MAX_WRITTEN)
        return Shape(n, 10 * n, request.minutes or 20 * n)
    # Forty ticked questions say nothing about how many written ones to set.
    usual = _median(
        [question_count(c) for c in cards], 2, MAX_TICKED if request.style == PAST else 12,
    )
    if request.style == MCQ:
        n = _clamp(request.count or 20, 4, MAX_TICKED)
        return Shape(n, 2 * n, request.minutes or 2 * n)
    if request.style == MIXED:
        n = _clamp(request.count or 10, 4, 20)
        ordinary = 2 * _short_ones(n) + 12 * (n - _short_ones(n))
    else:
        most = MAX_TICKED if request.style == PAST else MAX_WRITTEN
        n = _clamp(request.count or round(usual or 5), 1 if request.count else 3, most)
        ordinary = 12 * n
    marks = round(_median([c.get("total_marks") for c in cards], 20, 200) or min(100, ordinary))
    usual_time = _median([_as_minutes(c.get("duration")) for c in cards], 20, 300)
    minutes = request.minutes or round(usual_time or 5 * round(marks * 1.8 / 5))
    return Shape(n, marks, minutes)


def _short_ones(questions: int) -> int:
    """How many of a mixed paper's questions are ticked or filled in."""
    return round(0.6 * questions)


def _variety(request: PaperRequest, shape: Shape) -> int:
    """How many kinds of question the paper should have. Left alone, a course
    on circuits gets five circuits. One topic may well need only one kind."""
    written = request.kind == SOLVE or request.style == CLASSICAL
    if not written or shape.questions < 3 or (request.kind == SOLVE and request.topic):
        return 1
    return min(4, (shape.questions + 1) // 2)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _named(names: Sequence[str]) -> str:
    """"Q1, Q3 and Q4"."""
    return " and ".join(filter(None, (", ".join(names[:-1]), names[-1])))


def _people(names: Sequence[str]) -> str:
    """"Dr Haddad and Dr Omar". A long list is only counted."""
    return f"{len(names)} lecturers" if len(names) > 3 else _named(names)


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


_PERSON = frozenset((
    "dr", "prof", "professor", "mr", "mrs", "ms", "eng", "doctor", "lecturer", "د", "أ", "دكتور",
    "الدكتور",
))
_JOINING = frozenset(("the", "of", "in", "on", "for", "and", "by", "from", "with", "about"))
_WHICH = ("lecturer", "year", "term", "kind")  # what tells one past paper from another


def _words(text: object) -> list[str]:
    return re.findall(r"[\w\-]+", str(text or "").lower())


def _words_of(card: dict, keys: Sequence[str]) -> set[str]:
    return {w for k in keys for w in _words(card.get(k))}


def papers_for(cards: Sequence[dict], topic: str) -> tuple[list[dict], str]:
    """The past papers a topic names ("Dr Smith 2023 circuits") and what is
    left of it as the subject. Every paper, and the whole topic, when it names
    none of them."""
    asked = [w for w in _words(topic) if w not in _PERSON and w not in _JOINING]
    best, chosen = 0, list(cards)
    for card in cards:
        about = _words_of(card, (*_WHICH, "course"))
        hits = sum(w in about for w in asked)
        if hits > best:
            best, chosen = hits, [card]
        elif hits and hits == best:
            chosen.append(card)
    if not best:
        return list(cards), topic
    # Who set it and when say which papers; what is left says what about.
    which = _PERSON.union(*(_words_of(c, _WHICH) for c in chosen))
    left = [w for w in topic.split() if not set(_words(w)) <= which]
    while left and left[0].lower() in _JOINING:
        left.pop(0)
    while left and left[-1].lower() in _JOINING:
        left.pop()
    # The course by its name is the whole course, not a topic in it.
    subject = set(_words(" ".join(left))) - _JOINING
    for card in chosen:
        course = _words_of(card, ("course",)) - _JOINING
        if subject and subject <= course and len(subject) >= 0.6 * len(course):
            return chosen, ""
    return chosen, " ".join(left)


# What the paper reader calls a format (`exams.extract.FORMATS`) -> ours.
_FORMAT_KINDS = {
    "mcq": "mcq", "truefalse": "truefalse", "fill": "fill", "matching": "matching",
    "ordering": "matching", "short": "explain", "long": "essay", "calc": "problem",
    "case": "case", "mistake": "explain", "other": "problem",
}


def _kinds_for(request: PaperRequest, cards: Sequence[dict]) -> tuple[str, ...]:
    if request.kind == SOLVE or request.style == CLASSICAL:
        return WRITTEN
    if request.style == MCQ:
        return ("mcq",)
    if request.style == PAST and cards:
        seen = {_FORMAT_KINDS.get(q.get("format") or "", "problem")
                for c in cards for q in c.get("questions") or []}
        if seen & {"problem", "essay"}:  # written work comes in every form
            seen |= set(WRITTEN)
        return tuple(k for k in KINDS if k in seen) or tuple(KINDS)
    return tuple(KINDS)


def _style_lines(request: PaperRequest, cards: Sequence[dict], shape: Shape) -> list[str]:
    if request.kind == SOLVE or request.style == CLASSICAL:
        drawn = max(1, round(shape.questions * 0.6))
        lines = [
            "Written questions only, each solved on paper with its working shown. No multiple "
            "choice, no true or false, no filling in blanks.",
            f"If the subject uses figures, data or tables at all, at least {drawn} of the "
            "questions are built on one: a circuit, a table, a graph, gates, a network, code.",
        ]
        if _variety(request, shape) > 1:
            lines.append(
                f"At least {_variety(request, shape)} different kinds of question. A paper of "
                "circuits alone, or of word problems alone, tests one skill over and over. Even in "
                "a course on circuits, one question completes a table of measurements, one reads a "
                "graph, one designs something to a specification."
            )
        return lines
    if request.style == MCQ:
        return ["Multiple-choice questions only. Each one needs a calculation or a decision in a "
                "concrete case, not the memory of a definition."]
    if request.style == PAST and cards:
        counted = Counter(
            _FORMAT_KINDS.get(q.get("format") or "", "problem")
            for c in cards for q in c.get("questions") or []
        )
        total = sum(counted.values()) or 1
        mix = ", ".join(
            f"{KINDS[k].label} {round(100 * n / total)}%" for k, n in counted.most_common()
        )
        return [f"Keep the mix and the order of question kinds of the past papers ({mix})."]
    short = _short_ones(shape.questions)
    return [f"{_count(short, 'short question')} first, in a section of their own, worth 1 to 3 "
            "marks each: multiple choice, true or false, fill in the blank, matching. Then "
            f"{_count(shape.questions - short, 'written question')}, solved on paper with the "
            "working shown, which carry most of the marks."]


# -- reading the plan ----------------------------------------------------------------

_KIND_WORDS = {
    "calculation": "problem", "numerical": "problem", "calc": "problem", "exercise": "problem",
    "proof": "derivation", "prove": "derivation", "derive": "derivation",
    "chart": "graph", "plot": "graph", "diagram": "problem", "data": "table",
    "program": "code", "programming": "code", "algorithm": "network", "tree": "network",
    "logiccircuit": "logic", "gates": "logic", "truthtable": "logic",
    "casestudy": "case", "scenario": "case", "long": "essay", "short": "explain",
    "shortanswer": "explain", "compare": "explain", "definition": "explain",
    "multiplechoice": "mcq", "truefalse": "truefalse", "trueorfalse": "truefalse",
    "fillintheblank": "fill", "match": "matching",
}


def _line(value: object, limit: int) -> str:
    return " ".join(sanitize_untrusted(str(value or ""), limit * 2).split())[:limit].strip()


def _kind(value: object, allowed: Sequence[str]) -> str:
    key = re.sub(r"[^a-z]", "", str(value or "").lower())
    key = _KIND_WORDS.get(key, key)
    if key in allowed:
        return key
    return "problem" if "problem" in allowed else allowed[0]


def share_marks(wanted: Sequence[float], total: int, least: Sequence[int]) -> list[int]:
    """Whole marks per question that add up to the paper's total, in the
    proportions planned."""
    if not wanted:
        return []
    weights = [w if w > 0 else 1.0 for w in wanted]
    planned = [max(low, round(w)) for w, low in zip(weights, least, strict=True)]
    if 0.85 * total <= sum(planned) <= 1.15 * total and all(w == round(w) for w in weights):
        return planned  # close enough, and rounder numbers than any rescaling gives
    total = max(total, sum(least))
    exact = [w * total / sum(weights) for w in weights]
    marks = [max(low, int(x)) for x, low in zip(exact, least, strict=True)]
    by_rest = sorted(range(len(marks)), key=lambda i: int(exact[i]) - exact[i])
    i = 0
    while sum(marks) < total:
        marks[by_rest[i % len(marks)]] += 1
        i += 1
    while sum(marks) > total:
        most = max((i for i in range(len(marks)) if marks[i] > least[i]), key=lambda i: marks[i])
        marks[most] -= 1
    return marks


class NotTaught(Exception):
    """The documents teach nothing about what was asked for."""


def read_plan(reply: str, allowed: Sequence[str], shape: Shape) -> Plan:
    """The plan from the chief examiner's reply. Raises ValueError, in words
    that can be sent back, when it cannot be used, and NotTaught when there is
    nothing to plan from."""
    data = _json_object(reply)
    if data is None:
        raise ValueError("it was not one JSON object")
    if data.get("covered") is False:
        raise NotTaught
    found: list[dict[str, Any]] = []
    sections = data.get("sections")
    if not isinstance(sections, list):
        sections = [{"title": "", "questions": data.get("questions")}]
    for section in sections:
        if not isinstance(section, dict):
            continue
        # Its marks are added up when it is printed.
        title = re.sub(r"[\s(\[·:,-]*\d+\s*marks?\b[)\]]*", "", _line(section.get("title"), 90))
        for raw in section.get("questions") or []:
            if isinstance(raw, dict) and _line(raw.get("asks"), 900):
                found.append({**raw, "section": title})
    found = found[: shape.questions]
    if not found:
        raise ValueError('it held no questions with an "asks"')
    kinds = [_kind(q.get("kind"), allowed) for q in found]
    least = [3 if KINDS[k].written else 1 for k in kinds]
    marks = share_marks([_number(q.get("marks")) for q in found], shape.marks, least)
    questions = []
    for raw, kind, mark in zip(found, kinds, marks, strict=True):
        topic = _line(raw.get("topic"), 80) or KINDS[kind].label
        level, asks = _line(raw.get("level"), 10).lower(), _line(raw.get("asks"), 900)
        questions.append(Planned(
            kind=kind, topic=topic, level=level if level in LEVELS else "medium", marks=mark,
            asks=_without_series(asks) if kind == "design" else asks if KINDS[kind].written
            else _without_options(asks),
            search=_line(raw.get("search"), 200) or topic,
            section=raw["section"],
        ))
    return Plan(
        title=_line(data.get("title"), 120).lstrip("# ") or "Practice exam",
        language=re.sub(r"[^\w ()\-]", "", _line(data.get("language"), 30)) or "English",
        # One sentence: what comes after it are rules that nobody asked for.
        questions=questions, instructions=re.split(
            r"(?<=[.!?؟。])\s+", _line(data.get("instructions"), 300), maxsplit=1,
        )[0],
    )


def _without_options(asks: str) -> str:
    """What a question asks, when the plan gives its options as well. Whoever
    writes the question makes them, from mistakes."""
    options = r"\s+(?:options\W+)?\(?A[).:]\s(?=.*\s\(?B[).:]\s.*\s\(?C[).:]\s)"
    return re.split(options, asks, maxsplit=1, flags=re.IGNORECASE)[0]


_SERIES = re.compile(
    r"\s*\((?:[^()]*\bE\d{1,2}\b[^()]*|(?:\d[\d.]*\s?[^\W\d]{0,3}\s?,\s?){2,}[^()]*)\)"
    r"|\s+from\s+the\s+E\d{1,2}\s+series\b"
    r"|\bstandard\s+(?=(?:resistor|capacitor|component|value)s?\b)", re.IGNORECASE
)


def _without_series(asks: str) -> str:
    """What a design question asks, without the list its values are to come from
    (E12 and the like). Who solves that tries pair after pair, and two examiners
    stop at different ones: nearly every such question ended in a dispute."""
    return _SERIES.sub("", asks)


def _own_title(title: str, taken: Sequence[str]) -> str:
    """The title, numbered when the conversation has a paper of that name:
    answers find the paper they belong to by its title."""
    used, name, number = {t.lower() for t in taken}, title, 1
    while name.lower() in used:
        number += 1
        name = f"{title} ({number})"
    return name


def _worth(plan: Plan) -> tuple[int, int]:
    """What makes one plan better than another: questions, then variety."""
    return len(plan.questions), len({q.kind for q in plan.questions})


def _number(value: object) -> float:
    try:
        return max(0.0, min(200.0, float(str(value))))
    except ValueError:
        return 0.0


# -- the builder ---------------------------------------------------------------------


class PaperBuilder:
    """One paper being made."""

    def __init__(
        self,
        request: PaperRequest,
        *,
        llm: Any,
        search: Search,
        checker: Any = None,
        cards: Sequence[dict] | None = None,
        profile: dict[str, Any] | None = None,
        meter: Any = None,
        at_once: int = 4,
        timeout_s: float = 150.0,
        check: bool = True,
        question_tokens: int = 0,
        rng: random.Random | None = None,
    ) -> None:
        self._request = request
        self._desk = Examiner(
            llm, search=search, meter=meter, at_once=at_once, timeout_s=timeout_s
        )
        # Writing wants variety; solving a question again wants none.
        self._second = SecondExaminer(self._desk, checker or llm)
        self._all_cards = list(cards or [])
        self._cards, self._subject = papers_for(self._all_cards, request.topic)
        self._profile = profile or {}
        self._meter = meter
        self._shape = shape_of(request, self._cards)
        self._check = check
        self._question_tokens = question_tokens
        self._rng = rng or random.Random()
        self._paper_files = {source_key(str(c.get("path") or c.get("file") or ""))
                             for c in self._all_cards}
        self._overview: list[RetrievedChunk] = []
        self._plan = Plan("Practice exam", "English", [])
        self._failure: Exception | None = None

    def _is_paper(self, chunk: RetrievedChunk) -> bool:
        return source_key(chunk.source) in self._paper_files

    # -- 1. plan --

    async def _evidence(self) -> str:
        """What the chief examiner reads: the past papers, and what the course
        documents teach."""
        topics = [self._subject] if self._subject else []
        if not topics:
            counted = Counter(
                str(q.get("topic") or "").strip().lower()
                for c in self._cards for q in c.get("questions") or []
            )
            counted.pop("", None)
            topics = [t for t, _ in counted.most_common(3)]
        if not topics:
            topics = [str(t) for t in (self._profile.get("topics") or [])[:3]]
        if not topics:
            topics = ["the methods, formulas and worked examples of this course"]
        found = await asyncio.gather(*(self._desk.find(t, 8) for t in topics))
        self._overview = _merged(found)[:14]

        parts: list[str] = []
        if self._cards:
            parts.append(
                "The past exam papers:\n"
                + wrap_untrusted("past exam papers", papers_overview(self._cards, 9000))
            )
        on_shelf = [
            *(f"File: {name}" for name in self._profile.get("documents") or []),
            *(f"Topic: {topic}" for topic in self._profile.get("topics") or []),
        ]
        if on_shelf:
            parts.append(
                "What is on the shelf:\n"
                + wrap_untrusted("shelf", sanitize_untrusted("\n".join(on_shelf), 2500))
            )
        if self._overview:
            parts.append(
                "Passages from the documents:\n"
                + "\n".join(envelope(c, _OVERVIEW_CHARS) for c in self._overview)
            )
        return "\n\n".join(parts) or "(the documents gave nothing for this topic)"

    def _brief(self) -> str:
        request, shape = self._request, self._shape
        lines = [
            f"Exactly {_count(shape.questions, 'question')}, {shape.marks} marks in all, "
            f"{shape.minutes} minutes.",
            f'The student asked for: "{self._subject}". Every question is on that itself. What '
            "else the course teaches stays out, also as a part of a question. When it is narrow, "
            "look at it from different sides: carry the method out, go backwards from a result, "
            "read or complete its code, find the mistake in somebody's work, compare two cases, "
            "say what it costs and where it fails." if self._subject
            else "On the whole course, as the material above shows it.",
        ]
        if request.difficulty in LEVELS:
            lines.append(f"Every question is {request.difficulty}: {LEVELS[request.difficulty]}.")
        else:
            lines.append("From easy to hard across the paper. " + " ".join(
                f"{name.capitalize()} is {what}." for name, what in LEVELS.items()
            ))
        lines += _style_lines(request, self._cards, shape)
        if request.kind == MOCK and self._cards:
            lines.append(
                "It continues the series of the past papers: the same sections, balance of "
                "topics and way of asking, with new questions. Topics that come back paper "
                "after paper come back here."
            )
        if request.kind == SOLVE:
            lines.append("A set of problems to practise on, in one section without a title.")
        lines.append(
            "Where the subject allows it, set the situations in places such as "
            + ", ".join(self._rng.sample(_SETTINGS, 4)) + "."
        )
        # Left alone, a model makes every search tree of 50, 30, 70, 20, 40.
        lines.append(
            "The entries of a list, the keys of a tree or a hash table and the weights of a "
            "network mean nothing by themselves. They come from the row of their question here, "
            "as many as it needs and in any order, never from a textbook. Every other number is "
            "what it would be in reality, and no question is about its row:"
        )
        for number in range(1, shape.questions + 1):
            keys, weights = self._numbers()
            lines.append(f"  - question {number}: {keys}; weights {weights}")
        earlier = layout.questions(request.avoid)[:12]
        if earlier:
            lines.append("The student already has the questions below. Plan different ones:")
            lines += [f"  - {q.kind}: {_line(q.question, 160)}" for q in earlier]
        return "\n".join(line if line.startswith("  ") else f"- {line}" for line in lines)

    def _numbers(self) -> tuple[str, str]:
        """Keys and weights for one question, other ones every time."""
        keys, weights = self._rng.sample(range(11, 99), 9), self._rng.sample(range(2, 20), 8)
        return ", ".join(map(str, keys)), ", ".join(map(str, weights))

    async def plan(self) -> Plan:
        request = self._request
        allowed = _kinds_for(request, self._cards)
        what = {
            MOCK: "a new mock exam", TEST: "a practice exam", SOLVE: "a set of practice problems",
        }[request.kind]
        with step(
            trace_steps.PAPER_PLAN, topic=request.topic, style=request.style,
            questions=self._shape.questions, past_papers=len(self._cards),
        ) as s:
            evidence = await self._evidence()
            if not self._overview and not self._cards:
                raise NotTaught
            user = fill(
                prompts.PLAN_USER, what=what, evidence=evidence, brief=self._brief(),
                kinds="\n".join(f"- {k}: {KINDS[k].about}" for k in allowed),
            )
            plan: Plan | None = None
            wanted = _variety(request, self._shape)
            for _ in range(2):
                reply = await self._desk.ask(prompts.PLAN_SYSTEM, user)
                try:
                    found = read_plan(reply, allowed, self._shape)
                    if plan is None or _worth(found) > _worth(plan):
                        plan = found
                    questions, kinds = _worth(found)
                    short = self._shape.questions - questions
                    if not short and kinds >= wanted:
                        break
                    unused = [k for k in allowed if k not in {q.kind for q in found.questions}]
                    fault = f"it planned {_count(short, 'question')} too few" if short else (
                        f"it uses {_count(kinds, 'kind')} of question, and the paper needs at "
                        f"least {wanted}. Keep the best questions and change the others, for "
                        f"example to {', '.join(unused)}"
                    )
                except ValueError as exc:
                    fault = str(exc)
                log.warning("paper_plan_unusable", reason=fault)
                user += (
                    f"\n\nYour last reply could not be used: {fault}. "
                    "Reply with the whole JSON object and nothing else."
                )
            plan = plan or self._plain_plan(allowed)
            plan = replace(plan, title=_own_title(plan.title, request.titles))
            s.output(
                title=plan.title, questions=len(plan.questions),
                marks=sum(q.marks for q in plan.questions),
                kinds=[KINDS[q.kind].label for q in plan.questions],
            )
        return plan

    def _plain_plan(self, allowed: Sequence[str]) -> Plan:
        """A plan made here, when the model twice gave none that can be read:
        the topics the papers and the shelf name, a written question on each."""
        counted = Counter(
            str(q.get("topic") or "").strip()
            for c in self._cards for q in c.get("questions") or []
        )
        counted.pop("", None)
        topics = (
            [self._subject] if self._subject
            else [t for t, _ in counted.most_common(20)]
            or [_line(t, 80) for t in self._profile.get("topics") or []]
            or ["the main method of this course"]
        )
        n = self._shape.questions
        marks = share_marks([1.0] * n, self._shape.marks, [1] * n)
        levels = list(LEVELS)
        kind = "problem" if "problem" in allowed else allowed[0]
        asks = _ANOTHER if KINDS[kind].written else _ANOTHER_SHORT
        questions = []
        for i in range(n):
            topic = topics[i % len(topics)]
            questions.append(Planned(
                kind=kind, topic=topic, level=levels[len(levels) * i // n], marks=marks[i],
                asks=asks.format(topic=topic), search=topic,
            ))
        return Plan("Practice exam", "the language of the passages below", questions)

    # -- 2. write --

    def _material(
        self, chunks: list[RetrievedChunk], most: int
    ) -> tuple[str, dict[str, RetrievedChunk]]:
        """The passages for one question, and the tags to cite them by. Past
        papers only show how the course asks, unless they are all there is."""
        course = [c for c in chunks if not self._is_paper(c)][:most]
        past = [c for c in chunks if self._is_paper(c)][:most // 2 if course else most]
        tags: dict[str, RetrievedChunk] = {}
        parts: list[str] = []
        if course:
            parts.append("From the course:\n" + tagged(course, PASSAGE_CHARS, tags))
            if past:
                parts.append(
                    "From past papers, to show how this course asks. Never reprint these:\n"
                    + "\n".join(envelope(c, PASSAGE_CHARS) for c in past)
                )
        elif past:
            parts.append(
                f"{prompts.NO_COURSE_MATERIAL}\nFrom past papers. Never reprint these:\n"
                + tagged(past, PASSAGE_CHARS, tags)
            )
        return "\n\n".join(parts) or "(no passage was found)", tags

    def _also(self, kind: str) -> str:
        """What the plan does not say. Left to themselves, models put the right
        option second and make most statements false."""
        said = [f"It must show {KINDS[kind].shows}."] if KINDS[kind].shows else []
        if kind == "mcq":
            said.append(f"The right option is {self._rng.choice('ABCD')}.")
        if kind == "truefalse":
            truth = self._rng.choice(("true", "false"))
            said.append(f"Write a statement that is {truth}, also where the plan gives another.")
        if kind in _WITH_LISTS:
            keys, weights = self._numbers()
            said.append(
                "Only where it needs entries of a list, keys or weights and the plan names none, "
                f"take them from here: {keys}; weights {weights}."
            )
        return "\n".join(said)

    async def _write(self, number: int, plan: Planned, why: str, last: bool) -> Written | str:
        """One question as it is printed, or why it cannot be. `why`: what was
        wrong with the one written before. `last`: whether there is no other try
        after this, and what can be lived with is."""
        kind = KINDS[plan.kind]
        with step(
            trace_steps.PAPER_WRITE, number=number, kind=kind.label, topic=plan.topic,
        ) as s:
            found = await self._desk.find(f"{plan.topic}. {plan.search}") or self._overview
            passages, tags = self._material(found, 4 if kind.written else 2)
            user = fill(
                prompts.WRITE_USER, title=self._plan.title, language=self._plan.language,
                kind=kind.label, topic=plan.topic, marks=plan.marks, asks=plan.asks,
                level=f"{plan.level}: {LEVELS[plan.level]}", also=self._also(plan.kind),
                guide=kind.guide, passages=passages,
            )
            if why:
                user += fill(prompts.WRITE_AGAIN, why=why)
            reply = await self._desk.ask(
                prompts.WRITE_SYSTEM if kind.written else prompts.WRITE_SHORT_SYSTEM, user
            )
            # Now and then the last tag is forgotten. A reply that was cut off is
            # as long as no solution is (`untidy`).
            reply += "</solution>"
            question = asked(next(iter(blocks(reply, "question")), ""))
            solution = scheme(next(iter(blocks(reply, "solution")), ""))
            fault = faults(plan.kind, question, solution)
            if not fault and not last:
                fault = missing(plan.kind, question, solution)
                if not fault and not kind.written:  # nobody corrects it, so it has to be right
                    fault = "; ".join(slips(question, solution)) or (
                        prompts.TYPED if typed(f"{question}\n\n{solution}") else ""
                    )
            s.output(written=not fault, **({"fault": fault} if fault else {}))
        if fault:
            return fault
        if not has_figure(plan.kind, question, solution):  # so it is a word problem
            plan = replace(plan, kind="problem")
        draft = Written(plan, question, solution, passages=list(tags.values()))
        return await self._finish(number, draft, tags)

    # -- 3. check --

    async def _finish(
        self, number: int, draft: Written, tags: dict[str, RetrievedChunk]
    ) -> Written | str:
        """A draft as it is printed: solved again, its marks counted, its
        citations checked and written out. Or why it cannot be printed."""
        if self._check:
            with step(
                trace_steps.PAPER_CHECK, number=number, kind=KINDS[draft.plan.kind].label,
            ) as s:
                changed = await self._second.check(draft)
                s.output(
                    checked=draft.checked, corrected=changed, disputed=bool(draft.disputed)
                )
        if untidy(draft.solution):
            return ALOUD
        draft.marks = worth(draft)
        draft.solution = (
            settle_marks(draft.question, draft.solution) if KINDS[draft.plan.kind].written
            else without_marks(draft.solution)
        )
        if draft.disputed:  # said where the solution is read, not only under the paper
            draft.solution += f"\n\n{_DISPUTED}"
        draft.used = [tags[t] for t in cited(draft.solution) if t in tags]
        draft.question = with_sources(draft.question, {})
        draft.solution = with_sources(draft.solution, tags) + f"\n\nTopic: {draft.plan.topic}."
        if not draft.used and draft.passages:  # say where the method came from all the same
            draft.used = draft.passages[:1]
            draft.solution += f" Written from [source: {source_key(draft.used[0].source)}]."
        return draft

    # -- 4. print --

    def _heading(self, plan: Plan, written: Sequence[Written] = ()) -> str:
        """The top of the paper, with its totals once every question is in."""
        request = self._request
        time = "Suggested time" if request.kind == SOLVE else "Time allowed"
        facts = [f"**{time}:** {self._shape.minutes} minutes"]
        if written:
            facts += [f"**Total marks:** {sum(w.marks for w in written):g}",
                      f"**Questions:** {len(written)}"]
        lines = [f"# {plan.title}", "", " · ".join(facts)]
        if request.kind == MOCK and self._cards:
            who = list(dict.fromkeys(str(c["lecturer"]) for c in self._cards if c.get("lecturer")))
            years = sorted({str(c["year"]) for c in self._cards if c.get("year")})
            when = f" ({' to '.join(dict.fromkeys((years[0], years[-1])))})" if years else ""
            by = f" by {_people(who)}" if who else ""
            lines += ["", f"**Modelled on:** {_count(len(self._cards), 'past paper')}{by}{when} "
                          f"[source: {EXAM_LABEL}]"]
        ticked = all(not KINDS[q.kind].written for q in plan.questions)
        lines += ["", plan.instructions or (
            "Answer every question. Each has one right answer." if ticked
            else "Answer every question. Show your working: most of the marks are for the method."
        )]
        return "\n".join(lines)

    def _ending(self, plan: Plan, written: Sequence[Written]) -> str:
        """What a reader has to know about how the paper was made."""
        said = [
            "These questions are new. The methods come from your documents; the situations and "
            "the numbers do not.",
        ]
        disputed = [f"Q{i}" for i, w in enumerate(written, 1) if w.disputed]
        unchecked = [
            f"Q{i}" for i, w in enumerate(written, 1) if not w.checked and not w.disputed
        ]
        if not unchecked and not disputed:
            said.append("Every solution was worked out a second time before you got it.")
        elif len(unchecked) == len(written):
            said.append("The solutions were not checked a second time, so read them with care.")
        else:
            if unchecked:
                said.append(
                    f"The second check did not finish for {_named(unchecked)}, so read "
                    f"{'that solution' if len(unchecked) == 1 else 'those solutions'} with care."
                )
            if disputed:
                said.append(
                    f"Two examiners got different results for {_named(disputed)}, so check "
                    f"{'that solution' if len(disputed) == 1 else 'those solutions'} yourself."
                )
        lost = len(plan.questions) - len(written)
        if lost:
            said.append(f"{_count(lost, 'more question')} could not be written.")
        lines = ["---", "", " ".join(said)]
        if self._request.kind == MOCK and not self._all_cards:
            lines += ["", "This shelf has no past papers yet, so the paper follows the course "
                          "documents. Add past papers and the next one follows their style."]
        lines += ["", "Send me your answers with your working and I'll mark them."]
        return "\n".join(lines)

    def _print(self, plan: Plan, written: Sequence[Written]) -> str:
        parts, section = [self._heading(plan, written)], None
        for number, item in enumerate(written, 1):
            if item.plan.section != section:
                section = item.plan.section
                if section:
                    worth = sum(w.marks for w in written if w.plan.section == section)
                    parts.append(f"## {section} · {worth:g} marks")
            parts.append(_printed(number, item))
        parts.append(self._ending(plan, written))
        return "\n\n".join(parts)

    async def _question(self, number: int, plan: Planned) -> Written | None:
        """One question of the plan, written and checked. What cannot be printed
        is written again from the same plan, with the reason, and so is a
        question on which the examiners could not agree, or that they did not
        get to the end of: it is not clear. After that something else is asked
        on its topic, and as a word problem when none of its kind came out. Once
        the paper has used its tokens, what there is has to do. One that fails
        for good costs the paper that question, not the rest."""
        ticked = not KINDS[plan.kind].written
        done: Written | None = None
        usable, why = False, ""
        for left in reversed(range(_TRIES)):
            if not left:
                asks = (_ANOTHER_SHORT if ticked else _ANOTHER).format(topic=plan.topic)
                plan = replace(plan, kind=plan.kind if ticked or done else "problem", asks=asks)
            try:
                written = await self._write(number, plan, why, last=not left)
            except Exception as exc:
                log.warning("paper_question_failed", kind=plan.kind, error=str(exc)[:200])
                self._failure = exc
                break
            if isinstance(written, Written):
                why = written.disputed or (_UNFINISHED if written.unfinished else "")
                if done is None or done.disputed or not written.disputed:
                    done = written
                usable = not (ticked and done.disputed)
            else:
                why = written
            if not why or (usable and self._desk.spent):
                break
            log.warning("paper_question_again", kind=plan.kind, why=why)
        return done if usable else None

    async def build(self) -> QueryResult:
        channel = active_channel()
        try:
            plan = self._plan = await self.plan()
        except NotTaught:
            return self._not_taught()
        # The questions share it: an easy one leaves more for a hard one.
        self._desk.allowance = self._question_tokens * sum(
            1 if KINDS[q.kind].written else _TICKED_SHARE for q in plan.questions
        )
        if channel is not None:
            channel.draft(ANSWER)
            channel.token(self._heading(plan) + "\n\n")
        tasks = [
            asyncio.create_task(self._question(number, question))
            for number, question in enumerate(plan.questions, 1)
        ]
        written: list[Written] = []
        section = None
        try:
            for task in tasks:  # in the paper's order, each as soon as it is ready
                item = await task
                if item is None:
                    continue
                written.append(item)
                if channel is not None:
                    if item.plan.section and item.plan.section != section:
                        channel.token(f"## {item.plan.section}\n\n")
                    channel.token(_printed(len(written), item) + "\n\n")
                section = item.plan.section
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if channel is not None:
                channel.end()
        if not written:
            raise self._failure or RuntimeError("no question could be written")
        return self._result(
            self._print(plan, written), _merged([item.used for item in written]),
            [EXAM_LABEL] if self._cards else [],
        )

    def _result(self, answer: str, sources=(), labels=()) -> QueryResult:
        tokens_in, tokens_out = self._meter.totals if self._meter is not None else (0, 0)
        return QueryResult(
            answer=answer, sources=list(sources), source_labels=list(labels),
            input_tokens=tokens_in, output_tokens=tokens_out,
        )

    def _not_taught(self) -> QueryResult:
        """No paper rather than one on something else."""
        about = f' about "{self._subject}"' if self._subject else ""
        said = [f"Your documents teach nothing{about} that I can write fair questions from."]
        topics = [_line(t, 120) for t in (self._profile.get("topics") or [])[:4]]
        if topics:
            said += ["", "They do cover:", *(f"- {t}" for t in topics), ""]
        said.append(
            "Ask for a paper on one of those, or add the material that covers it." if topics
            else "Add your lecture notes, book or past papers to this shelf and ask again."
        )
        return self._result("\n".join(said))


def _merged(results: Sequence[Sequence[RetrievedChunk]]) -> list[RetrievedChunk]:
    """Several searches as one list, each passage once: every search's best
    first, then every search's second."""
    found: dict[str, RetrievedChunk] = {}
    for row in zip_longest(*results):
        for chunk in row:
            if chunk is not None:
                found.setdefault(chunk.chunk_id, chunk)
    return list(found.values())


def _printed(number: int, item: Written) -> str:
    return "\n\n".join((
        layout.heading(number, KINDS[item.plan.kind].label, item.marks),
        item.question,
        layout.quoted(item.solution),
    ))


async def build_paper(request: PaperRequest, **context: Any) -> QueryResult:
    """A new paper (or a few problems) as the answer to one question."""
    return await PaperBuilder(request, **context).build()


__all__ = [
    "NotTaught",
    "PaperBuilder",
    "Plan",
    "Planned",
    "Shape",
    "build_paper",
    "papers_for",
    "read_plan",
    "shape_of",
    "share_marks",
    "tidy",
]
