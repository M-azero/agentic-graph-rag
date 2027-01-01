"""Study commands: what "/quiz photosynthesis" in the chat box becomes.

A command is chosen from a fixed list, and the server writes its instructions.
What the person typed after the command is only the topic: cleaned, folded onto
one line and capped, so a pasted essay makes a long topic, never a second set
of instructions. The same builders serve the web chat and the MCP `study` tool,
so a quiz looks the same wherever it is asked for.

Answers follow a fixed layout the web chat turns into something to work with:

    ### Q1 · Multiple choice · 2 marks
    The question.
    A) ...
    B) ...
    > **Answer:** B. Why, in a sentence or two. [source: notes.pdf]

The chat shows each question as a card and keeps the answer hidden until asked;
anywhere else it is still plain, readable Markdown. Flashcards are one table
with the columns Front | Back | Source, which the chat turns into cards to
flip and a file to import into Anki or Quizlet.

The exam and predict commands read the past-paper overview that the
`exam_papers` tool gives (see `graphrag/exams`).

Four commands do not go to the agent at all. mock, test and solve have a paper
or a few problems written by the examiners in `graphrag/exams/paper.py`, and
mark has the answers to them marked (`graphrag/exams/marking.py`). For those a
command becomes a piece of work (`ExamJob`), not instructions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from graphrag.core.sanitize import sanitize_untrusted
from graphrag.exams.request import (
    CLASSICAL,
    MARK,
    MCQ,
    MOCK,
    PAPER,
    SOLVE,
    STYLES,
    TEST,
    ExamJob,
    PaperRequest,
)

MAX_TOPIC = 200
MAX_ANSWERS = 8000  # a student's answers to mark, working included

# id -> (name shown in the question heading, how to write it)
QUIZ_FORMATS: dict[str, tuple[str, str]] = {
    "mcq": (
        "Multiple choice",
        "four options A) to D), exactly one correct; the wrong ones plausible but clearly "
        "wrong according to the documents",
    ),
    "truefalse": (
        "True or false",
        "a statement with the options A) True and B) False; the answer says why, and "
        "corrects the statement when it is false",
    ),
    "fill": (
        "Fill in the blank",
        "a sentence from the documents with one key term replaced by _____; the answer "
        "is the missing term",
    ),
    "matching": (
        "Matching",
        "four to six numbered items and as many lettered descriptions, shuffled; the "
        "answer pairs them (1-C, 2-A, ...)",
    ),
    "ordering": (
        "Put in order",
        "four to six steps or events listed shuffled as A) to F); the answer gives the "
        "right order",
    ),
    "short": (
        "Short answer",
        "answerable in one to three sentences; the answer is a model answer and the key "
        "points a marker looks for",
    ),
    "long": (
        "Long answer",
        "an open question that needs a structured answer; the answer is a marking scheme: "
        "the points expected and the marks for each",
    ),
    "calc": (
        "Problem",
        "a problem to work out with the numbers, formulas or methods in the documents "
        "(only those); the answer shows the working step by step",
    ),
    "case": (
        "Case",
        "a short realistic scenario, then a question that applies the documents' ideas "
        "to it",
    ),
    "mistake": (
        "Find the mistake",
        "a statement or a worked solution with one error in it; the answer names the "
        "error and corrects it",
    ),
}
MIXED = "mixed"

DIFFICULTY = {
    "easy": "recall: facts, terms and definitions",
    "medium": "understanding: explain, compare, give an example",
    "hard": "application and analysis: use the ideas on new cases, find causes, judge",
    "mixed": "a mix of easy, medium and hard, in that order",
}

LEVELS = {
    "eli5": "someone new to the subject: plain words, one everyday analogy, no jargon left "
            "unexplained",
    "student": "a student learning the subject: clear steps, the documents' own terms, each "
               "new term defined once",
    "expert": "an expert: precise, technical, no basics",
}

LENGTHS = {"short": 150, "medium": 400, "long": 900}

LAYOUT = """\
Lay it out exactly like this, one block per question, with nothing between the blocks:

### Q1 · <format>{marks}
<the question>
<the options, one per line as A) ..., only for formats that have options>
> **Answer:** <the answer>. <one or two sentences on why> [source: ...]

Every question and every answer must come from a passage you read, and each answer
line ends with the citation of that passage. If my documents do not have enough
for this many questions, write fewer and say so."""

MARK_ME = (
    'After the last question add one line: "Reply with your answers (for example '
    '1B, 2 True, 3 photosynthesis) and I\'ll mark them."'
)


@dataclass(frozen=True)
class Command:
    """One study command: what it is called, and what it is for."""

    name: str
    title: str
    about: str
    preset: str  # the answer preset it runs with
    exam: bool = False  # reads the past-paper overview


COMMANDS: dict[str, Command] = {
    c.name: c
    for c in (
        Command("quiz", "Quiz", "Questions to test yourself, answers hidden until you look",
                "study"),
        Command("test", "Practice test", "A full written test with marks and worked solutions",
                "study"),
        Command("solve", "Problems to solve",
                "Written problems with circuits, tables and graphs, worked step by step", "study"),
        Command("mark", "Mark my answers", "Your answers marked step by step, and what to revise",
                "study"),
        Command("flashcards", "Flashcards", "Cards to flip, and a file for Anki or Quizlet",
                "study"),
        Command("summary", "Summary", "Key points, key terms and check questions", "study"),
        Command("explain", "Explain", "One idea explained, with an example and the sources",
                "study"),
        Command("plan", "Study plan", "A day-by-day plan through the shelf", "study"),
        Command("exam", "Exam patterns", "What the past papers ask, lecturer by lecturer",
                "exam", exam=True),
        Command("predict", "Predict questions", "The questions most likely next time, and why",
                "exam", exam=True),
        Command("mock", "New exam paper",
                "A complete new paper modelled on the past ones, with worked solutions",
                "exam", exam=True),
    )
}


def clean_topic(value: object, limit: int = MAX_TOPIC) -> str:
    """One line of the person's own text: control characters and template
    tokens removed, whitespace folded, capped."""
    text = sanitize_untrusted(str(value or ""), limit * 2)
    return " ".join(text.split())[:limit].strip()


def count(value: object, default: int, low: int, high: int) -> int:
    match = re.search(r"\d+", str(value or ""))
    if not match:
        return default
    return max(low, min(high, int(match.group())))


def quiz_format(value: object) -> str:
    key = clean_topic(value, 20).lower().replace(" ", "").replace("-", "").replace("_", "")
    aliases = {"multiplechoice": "mcq", "tf": "truefalse", "blank": "fill", "fillblank": "fill",
               "match": "matching", "order": "ordering", "essay": "long", "problem": "calc",
               "calculation": "calc", "scenario": "case", "error": "mistake"}
    key = aliases.get(key, key)
    return key if key in QUIZ_FORMATS else MIXED


def difficulty(value: object) -> str:
    key = clean_topic(value, 10).lower()
    return key if key in DIFFICULTY else "mixed"


def _subject(topic: str, fallback: str) -> str:
    return f'"{topic}"' if topic else fallback


def _format_lines(fmt: str) -> str:
    if fmt == MIXED:
        listed = "\n".join(f"- {name}: {how}" for name, how in QUIZ_FORMATS.values())
        return (
            "Mix the formats below, changing from question to question, and use the ones "
            "that suit each passage:\n" + listed
        )
    name, how = QUIZ_FORMATS[fmt]
    return f"Every question is {name}: {how}."


def _quiz(topic: str, opts: dict) -> str:
    n = count(opts.get("count"), 8, 1, 30)
    fmt = quiz_format(opts.get("format"))
    level = difficulty(opts.get("difficulty"))
    return f"""\
Write a quiz I can test myself with on {_subject(topic, "the main ideas of my documents")}: \
{n} questions, {level} difficulty ({DIFFICULTY[level]}).
{_format_lines(fmt)}

Search my documents first, several times with different words if the topic is wide. Then \
write questions worth answering, to the standard of a good examiner:
- Each question tests a different idea, and the ideas that carry the subject come first.
- Ask what an idea does, why it holds or when it applies, in a case the documents give. At \
most one question in four asks for a bare definition.
- A wrong option is what somebody who half understands would choose. No option gives itself \
away by its length or its wording.
- Every question makes sense on its own: never "according to the passage" or "as shown above".

{LAYOUT.format(marks="")}

{MARK_ME}"""


def _flashcards(topic: str, opts: dict) -> str:
    n = count(opts.get("count"), 15, 1, 50)
    return f"""\
Make {n} flashcards from my documents on {_subject(topic, "the most important ideas")}.
- One fact, term or idea per card. Front: a short question or term. Back: one or two \
sentences in the documents' own words.
- Prefer definitions, key figures, causes and effects, steps in a process, and pairs \
that are easy to confuse.
- Show them as one table with exactly the columns Front | Back | Source, where Source \
is the citation tag of the passage, like [source: notes.pdf]. Nothing else in the table.
Search my documents first."""


def _summary(topic: str, opts: dict) -> str:
    words = LENGTHS.get(clean_topic(opts.get("length"), 10).lower(), LENGTHS["medium"])
    what = f"what my documents say about {_subject(topic, '')}" if topic else "my documents"
    return f"""\
Summarise {what} for studying, in about {words} words.
Structure it as:
1. Overview: one paragraph.
2. Key points: bullets, each with its citation.
3. Key terms: each defined the way my documents define it.
4. Gaps: what the documents raise but leave open.
5. Three questions that test whether I understood.
Search my documents first."""


def _explain(topic: str, opts: dict) -> str:
    reader = LEVELS.get(clean_topic(opts.get("level"), 10).lower(), LEVELS["student"])
    idea = topic or "the main idea of my documents"
    return f"""\
Explain "{idea}" using my documents, for {reader}.
- Start with a one-sentence definition from my documents. Then explain how it works, \
give an example from my documents (or say there is none), and show how it connects to \
related ideas they cover.
- Cite the passage for each part. If they cover it only in part, say what is missing.
- Finish with one question that checks whether I understood.
Search my documents first, for the idea and the terms around it."""


def _plan(topic: str, opts: dict) -> str:
    days = count(opts.get("days") or topic, 7, 1, 60)
    minutes = count(opts.get("minutes"), 30, 10, 240)
    goal = re.sub(r"^\s*\d+\s*(days?)?\s*", "", topic).strip()
    aim = f" so that I can {goal}" if goal else ""
    return f"""\
Build me a {days}-day study plan through my documents{aim}, about {minutes} minutes a day.
1. Find the main subjects and how they connect (global_search, then hybrid_search).
2. Order the topics so each day builds on the days before. For each day: what to read \
(document names), the two or three key ideas, and three self-test questions my \
documents can answer.
3. Make the second-to-last day a review of the hardest topics and the last day a short \
mixed test.
4. If the documents are too thin for {days} days, say so and give a shorter plan."""


def _exam(topic: str, opts: dict) -> str:
    focus = f' for "{topic}"' if topic else ""
    return f"""\
I am about to sit this exam. Analyse the past exam papers on this shelf{focus}, the way an \
examiner who has read them all would brief a student.
1. Call exam_papers first: it lists every past paper found, with its course, lecturer, \
year, type and questions (topic, format, marks).
2. Report, citing [source: exam-papers] and the files:
   - The papers: one table with course | lecturer | year | type | questions | total marks.
   - How each lecturer builds a paper: the sections, how the marks are shared out, minutes \
per mark, and which kinds of question carry the marks (problems to solve, essays, multiple \
choice), as a share of the total.
   - What they make students do: calculate, derive, draw, complete a table, compare, \
justify. Quote one or two typical questions for each, in short.
   - The topics by weight: one table with topic | papers it was in | marks in all | last \
asked, most marks first.
   - Topics the course material teaches and no paper has asked yet (search the other \
documents for those).
   - How to prepare: the five things I must be able to do, in order of marks, each with the \
document to work from.
3. Count from the papers and never guess: where a paper does not show its marks or its year, \
leave the cell empty and say so.
4. If the shelf holds no past papers yet, say so, and that uploading them (PDFs or \
photos) to this shelf is all it takes."""


def _predict(topic: str, opts: dict) -> str:
    focus = f' by or for "{topic}"' if topic else ""
    return f"""\
Predict the questions most likely to come up in the next exam{focus}, the way an examiner \
who knows the course and its past papers would.
1. Call exam_papers first to see the past papers and their pattern. Then search the course \
documents for the topics that matter.
2. Give 8 to 12 predicted questions, the most likely first, with the same share of problems, \
essays and multiple choice as the past papers. For each:
   - the question the way that lecturer writes it, complete enough to practise on: what is \
given, what has to be found, and its parts;
   - its likely format and marks;
   - the evidence: the papers and years the topic came up in, and the marks it carried, or \
that the course teaches it and they have not examined it yet;
   - a confidence: high, medium or low.
3. Then list the topics to revise first, in order of marks, with the documents to read.
4. Say how many papers this rests on, and plainly that it is an estimate from the \
pattern, not knowledge of the real paper. With one or two papers, say the pattern is \
thin."""


# The commands the agent answers. The others are exam work (`study_request`).
_BUILDERS = {
    "quiz": _quiz, "flashcards": _flashcards, "summary": _summary, "explain": _explain,
    "plan": _plan, "exam": _exam, "predict": _predict,
}


# Option words that may follow (or lead) the topic: "/quiz cells 10 hard mcq".
_FORMAT_WORDS = {
    "mcq": "mcq", "multiplechoice": "mcq", "truefalse": "truefalse", "tf": "truefalse",
    "fill": "fill", "blank": "fill", "matching": "matching", "match": "matching",
    "ordering": "ordering", "order": "ordering", "short": "short", "long": "long",
    "essay": "long", "calc": "calc", "problem": "calc", "problems": "calc", "case": "case",
    "cases": "case", "mistake": "mistake", "mistakes": "mistake", "mixed": "mixed",
}
_LEVEL_WORDS = {"eli5": "eli5", "simple": "eli5", "simply": "eli5", "student": "student",
                "expert": "expert", "technical": "expert"}
_UNITS = {
    "day": "days", "days": "days", "min": "minutes", "mins": "minutes", "minute": "minutes",
    "minutes": "minutes", "question": "count", "questions": "count", "q": "count",
    "card": "count", "cards": "count", "flashcards": "count",
}

# The commands that have a paper written, and how each one is set.
_PAPERS = {"mock": MOCK, "test": TEST, "solve": SOLVE}
_PAPER_UNITS = {
    **_UNITS, "problem": "count", "problems": "count", "exercise": "count", "exercises": "count",
    "hour": "hours", "hours": "hours", "h": "hours",
}
_STYLE_WORDS = {
    "classical": "classical", "classic": "classical", "written": "classical", "past": "past",
    "mixed": "mixed", "mcq": "mcq", "mcqs": "mcq",
}
# "hard questions", "past papers", "classical style": the second word adds nothing.
_AFTER_A_STYLE = ("questions", "question", "problems", "papers", "paper", "style", "only", "level")
# "6 hard problems on circuits", "a new exam about circuits": what comes before
# the topic when a request is written as a sentence. Not "problem 3".
_PAPER_LEAD = re.compile(
    r"^(?P<some>(?:(?:an?|the|new|some|another|more|full|complete)\s+)*)"
    r"(?:(?P<count>\d{1,2})\s+)?(?:(?:new|more)\s+)?"
    r"(?:(?P<level>easy|medium|hard)\s+)?"
    r"(?:(?P<style>classical|classic|written|past|mixed|mcq|multiple[ -]choice)\s+)?"
    r"(?:questions?|problems?|exercises?|(?:mock\s+)?exam(?:\s+papers?)?|papers?|test)\b(?!\s+\d)"
    r"\s*(?P<on>(?:(?:on|about|for|from|in|covering|of)\b|[,:])\s*)?",
    re.IGNORECASE,
)


def _paper_lead(line: str) -> re.Match | None:
    """The words that only ask for a paper, if `line` starts with any. In
    "paper chromatography" or "the test statistic" they are the topic."""
    lead = _PAPER_LEAD.match(line)
    if lead is None:
        return None
    asks = (
        lead["on"] or lead["count"] or lead["level"] or lead["style"]
        or lead["some"].strip().lower() not in ("", "the") or lead.end() == len(line)
    )
    return lead if asks else None


def _paper_option(words: list[str], start: int, end: int, name: str, opts: dict) -> int:
    """How many words at the end are an option of a paper: none, one or two."""
    w = words[end - 1].lower().strip(",.;")
    before = words[end - 2].lower().strip(",.;") if end - 2 >= start else ""
    if w in _AFTER_A_STYLE and (before in _STYLE_WORDS or before in DIFFICULTY):
        return 1
    if f"{before} {w}" == "multiple choice":
        opts.setdefault("style", "mcq")
        return 2
    if w in _STYLE_WORDS:
        opts.setdefault("style", _STYLE_WORDS[w])
        return 1
    if w in DIFFICULTY:
        opts.setdefault("difficulty", w)
        return 1
    # "circuits 5". But "Physics 2" is a course to a mock, and to anything that
    # has its number already ("Physics 2, 5 problems").
    if (
        w.isdigit() and name != "mock" and "count" not in opts
        and not _names_a_part(words, end - 1, start)
    ):
        opts["count"] = int(w)
        return 1
    return 0


def _option(name: str, word: str, opts: dict, *, leading: bool) -> bool:
    """Take `word` as an option for command `name` if it is one; True if taken.
    Leading words are only numbers and difficulty, so a topic that starts with
    a format word ("case law") keeps it."""
    w = word.lower().strip(",.;")
    if w.isdigit():
        # Only where a number means something; "chapter 3" stays a topic.
        key = {"plan": "days", "quiz": "count", "flashcards": "count"}.get(name)
        if key is None:
            return False
        opts.setdefault(key, int(w))
        return True
    if w in DIFFICULTY and name == "quiz":
        opts.setdefault("difficulty", w)
        return True
    if leading:
        return False
    if name == "summary" and w in LENGTHS:
        opts.setdefault("length", w)
        return True
    if name == "quiz" and w in _FORMAT_WORDS:
        opts.setdefault("format", _FORMAT_WORDS[w])
        return True
    if name == "explain" and w in _LEVEL_WORDS:
        opts.setdefault("level", _LEVEL_WORDS[w])
        return True
    return False


_PART_WORDS = {
    "chapter", "chapters", "ch", "lecture", "lectures", "lec", "unit", "units", "week",
    "weeks", "section", "sections", "part", "parts", "lesson", "lessons", "module",
    "modules", "topic", "topics", "page", "pages", "slide", "slides", "sheet", "level",
}


def _names_a_part(words: list[str], i: int, start: int) -> bool:
    """A number that belongs to the word before it ("chapter 3"), or one too
    large to be a count (a year)."""
    w = words[i].strip(",.;")
    if not w.isdigit():
        return False
    if int(w) > 100:
        return True
    return i - 1 >= start and words[i - 1].lower().strip(",.;") in _PART_WORDS


_DANGLING = ("in", "for", "within", "over", "with", "and")
_LIKE_THE_PAST = re.compile(
    r"\b(?:like|as in|similar to|in the style of)\s+(?:the\s+|his\s+|her\s+|their\s+)?"
    r"(?:past|old|previous)\s+(?:exam\s+)?(?:papers?|exams?|ones)\b",
    re.IGNORECASE,
)


def split_options(name: str, text: object) -> tuple[str, dict]:
    """"cells 10 hard mcq" -> ("cells", {"count": 10, "difficulty": "hard",
    "format": "mcq"}). Options are read from the start and the end of what
    was typed; everything between is the topic."""
    line = clean_topic(text, MAX_TOPIC + 60)
    opts: dict = {}
    paper = name in _PAPERS
    if paper and (lead := _paper_lead(line)):
        line = line[lead.end():]
        if lead["count"]:
            opts["count"] = int(lead["count"])
        if lead["level"]:
            opts["difficulty"] = lead["level"].lower()
        if lead["style"]:
            opts["style"] = _STYLE_WORDS.get(lead["style"].lower(), "mcq")
    if paper and _LIKE_THE_PAST.search(line):
        line = _LIKE_THE_PAST.sub(" ", line)
        opts.setdefault("style", "past")
    words = line.split()

    def unit_pair(i: int) -> bool:
        # "7 days", "30 min", "10 questions"
        if i + 1 < len(words) and words[i].isdigit():
            unit = (_PAPER_UNITS if paper else _UNITS).get(words[i + 1].lower().strip(",.;"))
            if unit == "hours":
                opts.setdefault("minutes", 60 * int(words[i]))
                return True
            # Days mean something only to a plan, minutes to a plan and a paper.
            if unit == "count" or name == "plan" or (paper and unit == "minutes"):
                if unit:
                    opts.setdefault(unit, int(words[i]))
                return bool(unit)
        return False

    start = 0
    while start < len(words):
        if unit_pair(start):
            start += 2
        elif _option(name, words[start], opts, leading=True):
            start += 1
        else:
            break
    end = len(words)
    while end > start:
        if end - 2 >= start and unit_pair(end - 2):
            end -= 2
        elif end < len(words) and words[end - 1].lower() in _DANGLING:
            end -= 1  # "pass the final in 14 days": drop the "in"
        elif _names_a_part(words, end - 1, start):
            break  # "chapter 3", "lecture 12": part of the topic
        elif paper and (taken := _paper_option(words, start, end, name, opts)):
            end -= taken
        elif not paper and _option(name, words[end - 1], opts, leading=False):
            end -= 1
        else:
            break
    return " ".join(words[start:end])[:MAX_TOPIC].rstrip(" ,;"), opts


def strip_command(name: str, text: object) -> str:
    """What follows "/name" in what was typed (all of it if it has no "/name")."""
    raw = str(text or "").strip()
    match = re.match(rf"^/{re.escape(name)}\b", raw, re.IGNORECASE)
    return raw[match.end():].strip() if match else raw


def command_text(name: str, topic: object = "", options: dict | None = None) -> str:
    """The request the agent is given for a study command. For exam work, which
    goes round the agent, the short request itself."""
    if name not in _BUILDERS:
        return focus_text(name, topic)
    return _BUILDERS[name](clean_topic(topic), dict(options or {}))


def paper_request(name: str, topic: object = "", options: dict | None = None) -> PaperRequest:
    """What the examiners are asked to write for a mock, a test or problems."""
    opts = dict(options or {})
    wanted = clean_topic(opts.get("style"), 20).lower()
    style = wanted if wanted in STYLES else _STYLE_WORDS.get(wanted, CLASSICAL)
    kind = _PAPERS.get(name, SOLVE)
    return PaperRequest(
        # There is nothing to solve on paper in multiple choice: that is a test.
        kind=TEST if kind == SOLVE and style == MCQ else kind,
        topic=clean_topic(topic),
        style=style,
        difficulty=difficulty(opts.get("difficulty")),
        count=count(opts.get("count"), 0, 1, 40) or None,
        minutes=count(opts.get("minutes"), 0, 10, 300) or None,
    )


def focus_text(name: str, topic: object = "") -> str:
    """What the safety check, the router and the relevance gate read instead of
    the long instructions: the command and the person's topic, phrased as a
    request about their own documents (which it is)."""
    command = COMMANDS[name]
    subject = clean_topic(topic)
    if name == "mark":
        return f"Mark my answers to the practice questions from my documents: {subject}"
    if command.exam:
        return f"{command.title} from the past exam papers in my documents" + (
            f" for {subject}" if subject else ""
        )
    return f"{command.title} on {subject or 'the main ideas'} from my documents"


def display_text(name: str, topic: object = "") -> str:
    """How the request reads in the transcript: as it was typed."""
    subject = clean_topic(topic)
    return f"/{name} {subject}".strip()


def command_preset(name: str, shelf_preset: str | None) -> str:
    """The preset a command runs with: exam commands always use exam; study
    commands use exam on an exam shelf (its lecturers' style matters there)
    and study everywhere else."""
    command = COMMANDS[name]
    if command.exam or shelf_preset == "exam":
        return "exam"
    return command.preset


@dataclass(frozen=True)
class StudyRequest:
    """One command, ready to run."""

    question: str  # the instructions for the agent
    focus: str  # the short request the guard, the gate and the output check read
    shown: str  # what the transcript shows: the command as it was typed
    preset: str
    job: ExamJob | None = None  # exam work, which goes round the agent


def study_request(
    command: str, typed: str, options: dict | None, shelf_preset: str | None,
) -> StudyRequest:
    """A command as it was typed, or as an API client sent it. Options sent by
    name win over words in the text."""
    rest = strip_command(command, typed)
    preset = command_preset(command, shelf_preset)
    if command == "mark":
        # The one command whose text is the work itself: kept whole, line by
        # line, and read whole by the guard.
        answers = sanitize_untrusted(rest, MAX_ANSWERS).strip()
        focus = focus_text("mark") + answers
        shown = f"/mark\n{answers}".strip()
        return StudyRequest(focus, focus, shown, preset, ExamJob(MARK, text=answers))
    topic, opts = split_options(command, rest)
    opts.update(options or {})
    job = None
    if command in _PAPERS or (command == "quiz" and quiz_format(opts.get("format")) == "calc"):
        job = ExamJob(PAPER, paper=paper_request(command, topic, opts))
    return StudyRequest(
        question=command_text(command, topic, opts), focus=focus_text(command, topic),
        shown=display_text(command, rest), preset=preset, job=job,
    )


__all__ = [
    "COMMANDS",
    "DIFFICULTY",
    "QUIZ_FORMATS",
    "Command",
    "StudyRequest",
    "clean_topic",
    "command_preset",
    "command_text",
    "display_text",
    "focus_text",
    "paper_request",
    "split_options",
    "strip_command",
    "study_request",
]
