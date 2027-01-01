"""One exam question while it is being made: what was planned, what its writer
handed in, and everything a program can read off it without asking a model.

The writer, the second examiner and the printed paper (`exams.paper`,
`exams.checking`) all hold the same text, so it is put into one form here, and
looked over for what needs no examiner to see: a missing figure, marks that do
not add up, a marking scheme that thinks aloud.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from graphrag.core.types import RetrievedChunk
from graphrag.exams.arithmetic import comes_to, doubtful
from graphrag.exams.prompts import KINDS


@dataclass(frozen=True)
class Planned:
    kind: str
    topic: str
    level: str
    marks: int
    asks: str
    search: str
    section: str = ""


@dataclass
class Written:
    plan: Planned
    question: str
    solution: str
    checked: bool = False  # solved again by somebody else, with the same results
    disputed: str = ""  # what the examiners could not agree on
    unfinished: bool = False  # they were asked, and did not come to an end
    marks: float = 0
    passages: list[RetrievedChunk] = field(default_factory=list)  # to write it from
    used: list[RetrievedChunk] = field(default_factory=list)  # and those it cites


def blocks(text: str, name: str) -> list[str]:
    found = re.findall(rf"<{name}>(.*?)</{name}>", text, re.DOTALL | re.IGNORECASE)
    return [block.strip() for block in found]


FENCED = re.compile(r"(^[ \t]*```.*?^[ \t]*```[ \t]*$)", re.MULTILINE | re.DOTALL)


# Maths and code, or an index typed as HTML: "v<sub>C</sub>(t)" is printed as it
# stands, tags and all.
_INDEX = re.compile(
    r"(\$\$.+?\$\$|\$[^$\n]+\$|`[^`\n]+`)"
    r"|(?<![A-Za-z$\\])([A-Za-z]{1,4}|[\u0370-\u03ff]|\d+)<(sub|sup)>([^<>$\n]{1,20})</\3>",
    re.DOTALL | re.IGNORECASE,
)


def _as_maths(index: re.Match[str]) -> str:
    kept, base, which, at = index.groups()
    if kept:
        return kept
    base = rf"\mathrm{{{base}}}" if len(base) > 1 and base.isalpha() else base
    return f"${base}{'_' if which.lower() == 'sub' else '^'}{{{at.strip()}}}$"


# "$ \frac{1}{2} $" is printed as it stands: with a space inside it, a dollar sign
# is one of money. Only a formula has a command in it. Whole pairs come first,
# or the words between two formulas would be taken for one.
_SPACED = re.compile(
    r"\$\$.+?\$\$|`[^`\n]+`|\$(?!\s)[^$\n]+?(?<!\s)\$(?!\d)"
    r"|\$[ \t]*((?=[^$\n]*\\[A-Za-z])[^$\n]+?)[ \t]*\$(?!\d)",
    re.DOTALL,
)


def _tidy_prose(text: str) -> str:
    text = re.sub(r"\\\[\s*(.+?)\s*\\\]", lambda m: f"$${m.group(1)}$$", text, flags=re.DOTALL)
    text = re.sub(r"\\\(\s*(.+?)\s*\\\)", lambda m: f"${m.group(1)}$", text, flags=re.DOTALL)
    text = _SPACED.sub(lambda m: f"${m.group(1)}$" if m.group(1) else m.group(0), text)
    text = re.sub(r"[ \t]*<br\s*/?>[ \t]*", " ", _INDEX.sub(_as_maths, text), flags=re.IGNORECASE)
    text = re.sub(r"^>[ \t]?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^#{1,6}[ \t]+(.*?)[ \t#]*$", r"**\1**", text, flags=re.MULTILINE)
    return _line_by_line(re.sub(r"\n{3,}", "\n\n", text))


# A line that is a block of its own in Markdown, or belongs to one.
_BLOCK_LINE = re.compile(r"^\s*(?:\||[-*+]\s|\d+[.)]\s|>|\$\$|$)")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")


def _in_a_cell(line: str) -> str:
    """A row of a table in which a bar is the end of a cell and nothing else:
    $|Z|$ would end two."""
    return re.sub(
        r"\$(?!\s)([^$\n]+?)(?<!\s)\$",
        lambda m: "$" + re.sub(r"(?<!\\)\|", r"\\vert ", m.group(1)).rstrip() + "$", line,
    )


def _line_by_line(text: str) -> str:
    """Working is written one step to a line, and Markdown would run the lines
    together: each gets the two spaces that end a line there. A table gets the
    empty line before it that it needs, and a list the one after it: the next
    line would become part of its last item."""
    lines, out, in_maths = text.split("\n"), [], False
    for line, after in zip(lines, [*lines[1:], ""], strict=True):
        line, inside = line.rstrip(), in_maths
        if line.lstrip().startswith("|"):
            line = _in_a_cell(line)
        in_maths ^= bool(line.count("$$") % 2)
        if inside or in_maths:
            out.append(line)
        elif _BLOCK_LINE.match(line):
            out.append(line)
            ends = not after[:1].isspace() and not _BLOCK_LINE.match(after)
            if ends and _LIST_ITEM.match(line):
                out.append("")
        elif after.lstrip().startswith("|"):
            out += [line, ""]
        else:
            out.append(line if _BLOCK_LINE.match(after) else f"{line}  ")
    return "\n".join(out)


def tidy(text: str) -> str:
    """A question or a solution in the one form everything downstream reads:
    maths between dollar signs, no headings that would look like a new question,
    no label the page adds itself. Code and figures are left as they are: a
    "# comment" in a program is not a heading."""
    text = (text or "").replace("\r\n", "\n").strip()
    # "``` [2]" ends no block: the rest of the page would be printed as code.
    text = re.sub(r"^([ \t]*```)[ \t]*(?=\**\[\d)", r"\1\n", text, flags=re.MULTILINE)
    text = "".join(
        piece if piece.lstrip().startswith("```") else _tidy_prose(piece)
        for piece in FENCED.split(text)
    ).strip()
    return re.sub(
        r"^(?:(?:\*\*)?\s*(?:Question\s*\d*|Q\d+|Answer|Solution|Marking scheme|Model answer)"
        r"\s*(?:\*\*)?\s*[:.]\s*(?:\*\*)?|This question is worth [\d.]+ marks?\.)\s*",
        "", text, count=1, flags=re.IGNORECASE,
    ).strip()


def asked(text: str) -> str:
    """A question, tidied. Its parts are marked (a), and those of its solution
    **(a)**, whatever their writer did."""
    return re.sub(r"^([ \t]*)\*\*(\([a-h]\))\*\*", r"\1\2", tidy(text), flags=re.MULTILINE)


def scheme(text: str) -> str:
    """A solution, tidied. One that starts with its result ("2. For resistors
    in parallel ...") would be printed as the second item of a list."""
    return re.sub(r"^(?!1\.)(\d+(?:[.,]\d+)?)\.(?=\s)", r"**\1.**", tidy(text))


PART_MARKS = re.compile(r"\[(\d+(?:\.5)?)(?:\s*marks?)?\]\**\s*$", re.MULTILINE | re.IGNORECASE)


# A model that has to think on the page does it in the marking scheme: "Wait,
# error. Let me recalculate", three times over, with each wrong attempt left in.
# Sentences only: processes wait, laws hold on average, and HMM is a model.
_ALOUD = re.compile(
    r"(?:^|(?<=[.!?)\]] ))(?:(?:but |oh,? |no,? )?wait(?:[,!:]| [-–—])|actually,)|"
    r"(?<=\? )actually\b|"
    r"\bhold on[,!]|\b(?-i:[Hh]mm+)\b|\boops\b|"
    r"\blet me (?:re|check|correct|fix|try|think|see)|"
    r"\blet's (?:re-?(?:calc|do\b|think)|check[: ])|"
    r"\bI made an? (?:mistake|error|slip)|\bmy (?:mistake|error)\b|\bI(?: may have)? misread\b|"
    r"\bI(?: will|'ll) (?:re|write|correct|fix|assume|go with|make)|"
    r"\bor (?:some )?other error\b|\bis actually (?:correct|right|wrong)\b|"
    r"\bno (?:correct|standard|clear|obvious|valid) (?:derivation|calculation|mistake)\b|"
    r"\bnot (?:matching|obtained from)\b",
    re.IGNORECASE | re.MULTILINE,
)
# "The current is $v/0$? No: ..." takes a sum back. "Is 8/3 whole? No." asks
# something, and so does "5 + 1 > 9? No."
_TAKEN_BACK = re.compile(
    r"(?:^|(?<=[.!;:] ))(?!\W*(?:\(?[a-h]\)\W*)?(?:is|are|do|does|did|was|were|has|have|can|could|"
    r"will|would|should|compare|check)\b)(?![^?\n]*\\[lg](?:eq?|t)\b)(?=[^?\n]*[-+*/×·−\\])"
    r"(?:[^.?!<>≤≥\n]|\.(?=\d))*[\d$)] ?\? +(?:no|wait)\b",
    re.IGNORECASE | re.MULTILINE,
)
_LONGEST = 9000  # characters; a full scheme with a table for every step has half
ALOUD = "the solution shows its writer thinking aloud, and it is a printed document"


def untidy(solution: str) -> bool:
    """Does the scheme show its writer thinking instead of the solution?"""
    aloud = _ALOUD.search(solution) or _TAKEN_BACK.search(solution)
    return bool(aloud) or len(solution) > _LONGEST


# An exponent in raised characters, and then a fraction bar: e⁻ᵗ/τ on paper is
# (e⁻ᵗ)/τ. Powers such as 10⁻³ and m/s² read well enough.
_TYPED = re.compile(
    r"[⁺⁻]?[ᵃ-ᵿʰ-ˢⁱⁿ]+\s*/|[A-Za-z]⁻[ᵃ-ᵿʰ-ˢⁱⁿ]|\be⁻?[⁰¹²³⁴-⁹]+\s*/"
)
_MATHS = re.compile(r"\$\$.+?\$\$|\$[^$\n]+\$|`[^`\n]+`", re.DOTALL)
_TEX = re.compile(r"[\^_]\{|\\[a-zA-Z]{3,}")  # outside of dollar signs: e^{-t/τ}


def typed(text: str) -> bool:
    """Does it have formulas that only LaTeX can print?"""
    text = FENCED.sub("", text)
    return bool(_TYPED.search(text) or _TEX.search(_MATHS.sub("", text)))


# What a question of this kind is built on: without it, it is a word problem.
_SHOWN = {
    "circuit": r"^[ \t]*```circuit\b", "graph": r"^[ \t]*```plot\b",
    "logic": r"^[ \t]*```logic\b", "network": r"^[ \t]*```network\b", "code": r"^[ \t]*```",
    "table": r"^[ \t]*\|.+\|[ \t]*\n[ \t]*\|[ :|\-]+\|[ \t]*$",
}


# "In the circuit shown", and nothing is: what is spoken of, and how it would begin.
_POINTS_AT = (
    (r"\b(?:figure|circuit|graph|diagram|network|tree|plot|axes)\s+(?:(?:is|are)\s+)?"
     r"(?:shown|drawn|below|above)\b|\bin the (?:figure|diagram)\b", r"^[ \t]*```"),
    (r"\btable\s+(?:is\s+)?(?:shown|below|above)\b", r"^[ \t]*\|"),
)


# A tree or a circuit made of / and \\, in a block that names no language.
_TYPED_BLOCK = re.compile(r"^[ \t]*```(?:text)?[ \t]*\n(.*?)^[ \t]*```", re.MULTILINE | re.DOTALL)
_STROKES = re.compile(r"^[\s/\\|_]*[/\\][\s/\\|_]*$|[├└]", re.MULTILINE)


def has_figure(kind: str, question: str, solution: str) -> bool:
    """Does it have what a question of this kind is built on? A graph or a tree
    that the student has to draw is in the solution."""
    text = f"{question}\n{solution}" if kind in ("graph", "network") else question
    return kind not in _SHOWN or bool(re.search(_SHOWN[kind], text, re.MULTILINE))


def missing(kind: str, question: str, solution: str) -> str:
    """What the question should show the student and does not, for its writer."""
    if not has_figure(kind, question, solution):
        return f"it does not show {KINDS[kind].shows}"
    for spoken_of, there in _POINTS_AT:
        said = re.search(spoken_of, question, re.IGNORECASE)
        if said and not re.search(there, question, re.MULTILINE):
            return f'it says "{said.group()}", and there is none'
    if re.match(r"\(a\)", question):
        return ("it begins with part (a). The situation and all of its data come first, because "
                "the student sees nothing but the question")
    if any(_STROKES.search(block) for block in _TYPED_BLOCK.findall(f"{question}\n\n{solution}")):
        return ("it draws with characters. A tree is a ```network block, and a circuit, a graph "
                "and gates have blocks of their own")
    return ""


def worth(draft: Written) -> float:
    """What a question is worth: what its own parts add up to, unless that is
    so far from the plan that they cannot be marks."""
    parts = sum(float(m) for m in PART_MARKS.findall(FENCED.sub("", draft.question)))
    planned = float(draft.plan.marks)
    return parts if planned / 4 <= parts <= 3 * planned else planned


_PART_START = re.compile(r"^[ \t]*\**\(([a-h])\)\**", re.MULTILINE)
# A mark in a scheme stands apart; values[1] and f(x)[2] are not marks. "[1 mark
# for the table]" is one too, and so are "[1 for the table]" and "[2; in bold]".
_STEP_MARK = re.compile(
    r"(?<![\w\])}])\[(\d+(?:\.\d+)?)(?:\s*(?:marks?\b|for\b|;)[^\]\n]{0,60})?\](?!\()",
    re.IGNORECASE,
)


# What a scheme says about its marks in words. "[1] for each correct row, total
# [4]" is a rule for whoever marks: what it comes to is not the sum of its numbers.
_RULE = re.compile(
    r"\[[-–−]\s*\d|\baward(?:s|ed)?\s+\[?\d+(?:\.\d+)?\]?\s+marks?\b|"  # "[-1] if no table"
    r"\b(?:each|every)\b[^.\n\[]*\bearns?\b|\b\d+ (?:marks? )?for (?:each|every)\b|"
    r"\][ \t]*(?:marks?\s+)?(?:for\s+)?(?:each|every|per)\b"
    r"|\bmarks?\s+(?:for\s+)?(?:each|every|per)\b"
    r"|(?:^\W*|,\s*)total(?:\s+(?:for|of)\s+(?:this\s+|the\s+)?(?:part)?(?:\s*\([a-h]\))?)?"
    r"\W{0,4}(?:\[\d|\d+(?:\.\d+)?\s+marks?\b)"
    r"|\b(?:up to|at most|deduct)\s+\[?\d+(?:\.\d+)?\]?\s+marks?\b", re.IGNORECASE,
)
_ASIDE = re.compile(  # "(1 mark for each row)", "(award marks for the method)"
    r"[ \t]*\((?=[^()\n]*(?:\d\s+marks?\b|\bmarks?\s+(?:for|per)\b|\baward\b))[^()\n]*\)",
    re.IGNORECASE,
)
_IN_WORDS = re.compile(r"(?<=\S)[ \t]*\((\d+(?:\.\d+)?)\s*marks?\)", re.IGNORECASE)  # "(2 marks)"
_WHOLE = re.compile(rf"[ \t]*{_STEP_MARK.pattern}", re.IGNORECASE)
_CREDIT = re.compile(  # a mark, and what it is for
    rf"[ \t]*{_STEP_MARK.pattern}(?:[ \t]+for[ \t]+[^\[\n.;,]*[,;]?)?", re.IGNORECASE
)


def _parts(text: str) -> dict[str, tuple[int, int]]:
    """Where each lettered part stands; {} when there are none, or the letters
    are not in order."""
    hidden = FENCED.sub(lambda m: " " * len(m.group()), text)
    found = list(_PART_START.finditer(hidden))
    if not found or [m.group(1) for m in found] != list("abcdefgh")[: len(found)]:
        return {}
    ends = [*(m.start() for m in found[1:]), len(text)]
    return {m.group(1): (m.end(), end) for m, end in zip(found, ends, strict=True)}


def _shared(steps: list[float], given: float) -> list[float]:
    """`given` marks over the steps of a part, as near as whole or half marks
    come to the shares its writer had in mind; [] when there are more steps than
    half marks. What is left over goes to the later steps, where the result is."""
    whole = given >= len(steps) and not given % 1 and all(not step % 1 for step in steps)
    unit = 1.0 if whole else 0.5
    units = round(given / unit)
    if units < len(steps) or not sum(steps):
        return []
    wanted = [step / sum(steps) * units for step in steps]
    shares = [max(1, int(w)) for w in wanted]
    while sum(shares) != units:
        by = 1 if sum(shares) < units else -1
        # The step furthest from its share; none goes below the smallest mark.
        i = max(
            (i for i, share in enumerate(shares) if share + by > 0),
            key=lambda i: (by * (wanted[i] - shares[i]), by * i),
        )
        shares[i] += by
    return [share * unit for share in shares]


def without_marks(solution: str) -> str:
    """The solution of a question that is only ticked, which is right or wrong as
    a whole. A plain [1] stays: it may be the list a program prints."""
    return re.sub(r"[ \t]*\[\d+(?:\.\d+)?\s*marks?\b[^\]\n]*\]", "", solution, flags=re.IGNORECASE)


def _without_rules(body: str) -> str:
    """A part of a scheme without what it says about its marks in words."""
    kept = []
    for line in body.split("\n"):
        said = _ASIDE.sub("", line)
        if _RULE.search(said):
            sentences = re.split(r"(?<=[.;])\s+", said.strip())
            begins = said[:len(said) - len(said.lstrip())]
            said = begins + " ".join(s for s in sentences if not _RULE.search(s))
        if said.strip() or not line.strip():
            kept.append(said)
    return "\n".join(kept)


def _hidden(match: re.Match[str]) -> str:
    """Code, with brackets that are not taken for marks until it is done."""
    return match.group().replace("[", "\0")


def _steps(body: str) -> list[float]:
    return [float(m) for m in _STEP_MARK.findall(body)]


def _without_total(body: str, given: float) -> str:
    """A part of a scheme that says what the whole part is worth as well, before
    or after its steps, without that."""
    found = _steps(body)
    if len(found) < 3 or given not in found or sum(found) != 2 * given:
        return body
    return _WHOLE.sub(lambda m: "" if float(m.group(1)) == given else m.group(), body)


def _settled(body: str, given: float) -> str:
    """One part of a scheme, with steps that add up to what the part is worth."""
    # Nothing in a part is worth more than the part: "[45]" is a list.
    body = _STEP_MARK.sub(
        lambda m: m.group() if float(m.group(1)) <= given else _hidden(m), body
    )
    body = _IN_WORDS.sub(r" [\1]", body)
    body = re.sub(r"\[(\d+(?:\.\d+)?)\s*;[^\]\n]*\]", r"[\1]", body)
    body = re.sub(r"(?<=\d\])[ \t]*marks?(?=[ \t]*:)", "", body, flags=re.IGNORECASE)
    if not _steps(body):
        return body
    # "(a) [6]", and then its steps: that is what the part is worth, not a step.
    whole = re.match(rf"[ \t]*{_STEP_MARK.pattern}", body, re.IGNORECASE)
    if whole and float(whole.group(1)) == given and len(_steps(body)) > 1:
        body = body[whole.end():]
    bare = _without_rules(body)
    for said in (bare, _without_total(bare, given), body, _without_total(body, given)):
        if abs(sum(_steps(said)) - given) < 0.01:
            # A remark away from any mark gives marks that are not there.
            return "\n".join(
                line if _STEP_MARK.search(line) else _ASIDE.sub("", line)
                for line in said.split("\n")
            )
    body = bare
    shares = _shared(_steps(body), given)
    if shares:
        left = iter(shares)
        return _STEP_MARK.sub(lambda _: f"[{next(left):g}]", body)
    bare = re.sub(r"^[ \t]*[.,;:][ \t]*\n", "", _CREDIT.sub("", body), flags=re.MULTILINE)
    return f" [{given:g}]{bare}"


def settle_marks(question: str, solution: str) -> str:
    """The marks of each part's steps made to add up to what the question gives
    the part. One with too many steps for that keeps only its total."""
    asked = _parts(question)
    solution = re.sub(r"`[^`\n]+`", _hidden, FENCED.sub(_hidden, solution))
    for letter, (start, end) in reversed(_parts(solution).items()):
        at, to = asked.get(letter, (0, 0))
        given = sum(float(m) for m in PART_MARKS.findall(question[at:to]))
        if given:
            solution = solution[:start] + _settled(solution[start:end], given) + solution[end:]
    return solution.replace("\0", "[")


_IN_CELL = re.compile(r"^[ \t]*\|.*```", re.MULTILINE)
_OPTION_LINE = re.compile(r"^\s*(?:[-*]\s*)?\(?([A-H])[).][ \t]+(\S.*)", re.MULTILINE)


LETTERED = ("mcq", "truefalse")  # answered with the letter of an option
_TAGS = re.compile(r"</?(?:working|question|solution)>", re.IGNORECASE)


def faults(kind: str, question: str, solution: str) -> str:
    """Why a question cannot be used, in words for its writer; "" when it can."""
    if not question or not solution or _TAGS.search(question + solution):
        return "it did not hold one <question> and its <solution>, each complete"
    if _IN_CELL.search(f"{question}\n{solution}"):
        return "a cell of a table can hold words, numbers and formulas, but no drawing or program"
    if not KINDS[kind].written and untidy(solution):  # nobody puts that right
        return ALOUD
    if kind in LETTERED:
        letters = {letter for letter, _ in _OPTION_LINE.findall(question)}
        answer = re.match(r"\W*([A-H])\b", solution)
        if len(letters) < 2:
            return "the options were not on lines of their own, A) to D)"
        if not answer or answer.group(1) not in letters:
            return "the solution did not start with the letter of the right option"
    if kind == "matching" and len(re.findall(r"^\s*\(?\d+[.)]\s", question, re.MULTILINE)) < 4:
        return "it has fewer than four numbered items to match"
    return ""


def slips(question: str, solution: str) -> list[str]:
    """What a program finds wrong in the solution of a question that is only
    ticked: sums that do not come out, and a mistake behind an option that gives
    another value. Nobody reads that solution before it is printed."""
    found = [f"this sum is wrong: {sum_}" for sum_ in doubtful(solution, signs=False)]
    said = re.split(r"^\W*([A-H])[).]", solution, flags=re.MULTILINE)
    why = dict(zip(said[1::2], said[2::2], strict=True))
    for letter, option in _OPTION_LINE.findall(question):
        if comes_to(why.get(letter, ""), option) is False:
            found.append(f"what is said about option {letter} does not give {option.strip()}")
    return found


__all__ = [
    "ALOUD",
    "FENCED",
    "LETTERED",
    "PART_MARKS",
    "Planned",
    "Written",
    "asked",
    "blocks",
    "faults",
    "has_figure",
    "missing",
    "scheme",
    "settle_marks",
    "slips",
    "tidy",
    "typed",
    "untidy",
    "without_marks",
    "worth",
]
