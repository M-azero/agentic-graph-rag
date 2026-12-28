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

Exam commands (exam, predict, mock) read the past-paper overview that the
`exam_papers` tool gives (see `graphrag/exams`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from graphrag.core.sanitize import sanitize_untrusted

MAX_TOPIC = 200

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
        Command("test", "Practice test", "A full test with sections, marks and a marking scheme",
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
        Command("mock", "Mock exam", "A new paper in a lecturer's style, with a marking scheme",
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
Make a quiz on {_subject(topic, "the main ideas of my documents")}: {n} questions, \
{level} difficulty ({DIFFICULTY[level]}).
{_format_lines(fmt)}

Search my documents first, several times with different words if the topic is wide.

{LAYOUT.format(marks="")}

{MARK_ME}"""


def _test(topic: str, opts: dict) -> str:
    n = count(opts.get("count"), 12, 4, 40)
    level = difficulty(opts.get("difficulty"))
    return f"""\
Write a practice test on {_subject(topic, "everything in my documents")}, like a real \
exam paper: {n} questions, {level} difficulty ({DIFFICULTY[level]}).
- Group the questions into sections by format: start with quick ones (multiple choice, \
true or false, fill in the blank), then short answer, then one or two long answer, \
problem or case questions where the documents support them.
- Give every question its marks, and the total marks and a suggested time at the top.
{_format_lines(MIXED)}

Search my documents first, several times, to cover the whole subject.

{LAYOUT.format(marks=" · <marks> marks")}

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
Analyse the past exam papers on this shelf{focus}.
1. Call exam_papers first: it lists every past paper found, with its course, lecturer, \
year, type and questions (topic, format, marks).
2. Report, citing [source: exam-papers] and the files:
   - The papers: one table with course | lecturer | year | type | questions | total marks.
   - Each lecturer's style: how the paper is built (sections, how many questions), the \
formats they use and how often, their favourite topics, marks per topic, difficulty, and \
habits in how they word questions.
   - Topics that come back paper after paper, topics that appeared once, and topics in \
the course material never examined yet (search the other documents for those).
3. If the shelf holds no past papers yet, say so, and that uploading them (PDFs or \
photos) to this shelf is all it takes."""


def _predict(topic: str, opts: dict) -> str:
    focus = f' by or for "{topic}"' if topic else ""
    return f"""\
Predict the questions most likely to come up in the next exam{focus}.
1. Call exam_papers first to see the past papers and their pattern.
2. Give 8 to 12 predicted questions. For each: the question written the way that \
lecturer writes, its likely format and marks, why you expect it (how often the topic \
came up, how recently, how many marks it carried, or a topic they have not examined \
yet), and a confidence: high, medium or low.
3. Then list the topics to revise first, in order, with the documents to read.
4. Say how many papers this rests on, and plainly that it is an estimate from the \
pattern, not knowledge of the real paper. With one or two papers, say the pattern is \
thin."""


def _mock(topic: str, opts: dict) -> str:
    who = f'the lecturer or course "{topic}"' if topic else "the past papers on this shelf"
    return f"""\
Write a mock exam in the style of {who}.
1. Call exam_papers first to learn the structure: sections, number of questions, \
formats, marks, time and difficulty.
2. Write a new paper with the same structure, on the topics they test most, worded the \
way they word questions. New questions, never copies of past ones; take every fact from \
the course documents.
3. Put the total marks and the time at the top.

{LAYOUT.format(marks=" · <marks> marks")}

The answer line of each question is its model answer or marking scheme.

{MARK_ME}"""


_BUILDERS = {
    "quiz": _quiz, "test": _test, "flashcards": _flashcards, "summary": _summary,
    "explain": _explain, "plan": _plan, "exam": _exam, "predict": _predict, "mock": _mock,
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


def _option(name: str, word: str, opts: dict, *, leading: bool) -> bool:
    """Take `word` as an option for command `name` if it is one; True if taken.
    Leading words are only numbers and difficulty, so a topic that starts with
    a format word ("case law") keeps it."""
    w = word.lower().strip(",.;")
    if w.isdigit():
        # Only where a number means something; "chapter 3" stays a topic.
        key = {"plan": "days", "quiz": "count", "test": "count", "flashcards": "count"}.get(name)
        if key is None:
            return False
        opts.setdefault(key, int(w))
        return True
    if w in DIFFICULTY and name in ("quiz", "test"):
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


def split_options(name: str, text: object) -> tuple[str, dict]:
    """"cells 10 hard mcq" -> ("cells", {"count": 10, "difficulty": "hard",
    "format": "mcq"}). Options are read from the start and the end of what
    was typed; everything between is the topic."""
    words = clean_topic(text, MAX_TOPIC + 60).split()
    opts: dict = {}

    def unit_pair(i: int) -> bool:
        # "7 days", "30 min", "10 questions"
        if i + 1 < len(words) and words[i].isdigit():
            unit = _UNITS.get(words[i + 1].lower().strip(",.;"))
            # Days and minutes mean something only to a plan.
            if unit and (unit == "count" or name == "plan"):
                opts.setdefault(unit, int(words[i]))
                return True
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
        elif _names_a_part(words, end - 1, start):
            break  # "chapter 3", "lecture 12": part of the topic
        elif _option(name, words[end - 1], opts, leading=False):
            end -= 1
        else:
            break
    if end < len(words):  # "pass the final in 14 days": drop the dangling "in"
        while end > start and words[end - 1].lower() in ("in", "for", "within", "over", "with"):
            end -= 1
    return " ".join(words[start:end])[:MAX_TOPIC], opts


def strip_command(name: str, text: object) -> str:
    """What follows "/name" in what was typed (all of it if it has no "/name")."""
    raw = str(text or "").strip()
    match = re.match(rf"^/{re.escape(name)}\b", raw, re.IGNORECASE)
    return raw[match.end():].strip() if match else raw


def command_text(name: str, topic: object = "", options: dict | None = None) -> str:
    """The request the agent is given for a study command."""
    return _BUILDERS[name](clean_topic(topic), dict(options or {}))


def focus_text(name: str, topic: object = "") -> str:
    """What the safety check, the router and the relevance gate read instead of
    the long instructions: the command and the person's topic, phrased as a
    request about their own documents (which it is)."""
    command = COMMANDS[name]
    subject = clean_topic(topic)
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


__all__ = [
    "COMMANDS",
    "DIFFICULTY",
    "QUIZ_FORMATS",
    "Command",
    "clean_topic",
    "command_preset",
    "command_text",
    "display_text",
    "focus_text",
    "split_options",
    "strip_command",
]
