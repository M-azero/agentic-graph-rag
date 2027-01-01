"""The sums in a worked solution, done again without a model.

A language model sets a problem up well and then slips on 0.45 × 220. A marking
scheme with a wrong number in it is worse than none: the student "corrects"
right work. So every chain of equal numbers in a solution is worked out here,

    I = V / R = 12 V / 4.5 kΩ = 2.9 mA      <- 12 / 4.5 is 2.67

and the ones that do not hold are handed to the examiner who checks it
(`exams.paper`). They are hints, not verdicts: that examiner may find the line
was right and only its units were written loosely. So when in doubt (an unknown
symbol, a mismatch that is only a factor of ten) this stays quiet.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass

MAX_FOUND = 8
_CLOSE = 0.015  # solutions round as they go

# -- LaTeX to plain ----------------------------------------------------------------

_DROP = re.compile(
    r"\\(?:left|right|big|Big|bigg|Bigg|displaystyle|quad|qquad|limits|nonumber)\b|\\[,;:!> ]|~|&"
)
_WRAPPER = re.compile(
    r"\\(?:text|mathrm|mathbf|mathit|operatorname|textbf|boxed|mathsf|rm|unit)\s*\{([^{}]*)\}"
)
_FRACTION = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
_ROOT = re.compile(r"\\sqrt\s*\{([^{}]*)\}")
_POWER = re.compile(r"\^\s*\{([^{}]*)\}")
_WORDS = {
    r"\times": "*", r"\cdot": "*", r"\ast": "*", "×": "*", "·": "*", "∙": "*", "⋅": "*",
    r"\div": "/", "÷": "/", "−": "-", "–": "-", r"\pi": " pi ", "π": " pi ",
    r"\approx": "=", "≈": "=", r"\simeq": "=", r"\cong": "=", "≅": "=", "≃": "=",
    r"\Omega": "Ω", "Ω": "Ω", r"\mu": "µ", "μ": "µ", r"\%": "%", r"^\circ": "°", r"^{\circ}": "°",
    r"\degree": "°", r"\circ": "°", "²": "^2", "³": "^3", "√": "sqrt",
}
_FUNCTIONS = ("arcsin", "arccos", "arctan", "asin", "acos", "atan", "sin", "cos", "tan",
              "sqrt", "ln", "log", "exp")


def _plain(tex: str) -> str:
    """LaTeX or typed maths as one plain line of numbers and operators."""
    text = tex.replace("$", "")  # round a formula, or before an amount of money
    for word, plain in _WORDS.items():
        text = re.sub(re.escape(word) + r"(?![A-Za-z])", lambda _m, p=plain: p, text) \
            if word.startswith("\\") else text.replace(word, plain)
    text = _DROP.sub(" ", text)
    for _ in range(8):  # from the inside out
        before = text
        text = _WRAPPER.sub(r" \1 ", text)
        text = _POWER.sub(r"^(\1)", text)
        text = _ROOT.sub(r" sqrt(\1)", text)
        text = _FRACTION.sub(r"((\1)/(\2))", text)
        if text == before:
            break
    text = re.sub(r"\\(" + "|".join(_FUNCTIONS) + r")\b", r" \1", text)
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # 12,000


# -- one side of an equals sign -----------------------------------------------------

_BASE_UNITS = frozenset((
    "Ω", "ohm", "ohms", "V", "volt", "volts", "A", "amp", "amps", "W", "F", "H", "Hz", "J", "N",
    "Pa", "m", "g", "kg", "s", "C", "K", "mol", "L", "T", "Wb", "rad", "VA", "var", "VAR", "S",
    "eV", "bar", "min", "h", "hr", "hrs", "day", "days", "year", "years", "USD", "EUR", "bit",
    "bits", "B", "byte", "bytes", "rev", "rpm", "dB",
))
_SCALES = {"k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "m": 1e-3, "µ": 1e-6, "u": 1e-6, "n": 1e-9,
           "p": 1e-12, "c": 1e-2, "d": 1e-1}
_TOKEN = re.compile(
    r"\s*(?:(?P<number>\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?|\.\d+)|(?P<word>[A-Za-zµΩ]+)"
    r"|(?P<op>\*\*|[+\-*/^()])|(?P<mark>[°%]))"
)


def _unit(word: str) -> float | None:
    """What a unit scales its number by; None when it is not a unit."""
    if word in _BASE_UNITS:
        return 1.0
    if len(word) > 1 and word[0] in _SCALES and word[1:] in _BASE_UNITS:
        return _SCALES[word[0]]
    return None


def _tokens(text: str) -> list[tuple[str, str]] | None:
    out: list[tuple[str, str]] = []
    at, text = 0, text.rstrip()
    while at < len(text):
        match = _TOKEN.match(text, at)
        if not match:
            return None
        kind = str(match.lastgroup)
        out.append((kind, match.group(kind)))
        at = match.end()
    return out


def _expression(text: str, *, scaled: bool, degrees: bool) -> str | None:
    """A side as a Python expression over numbers, or None when it holds
    anything that is not one (a variable, a word)."""
    tokens = _tokens(text)
    if not tokens or not any(kind == "number" for kind, _ in tokens):
        return None
    out: list[str] = []
    ended = False  # whether what came before is a complete value
    begins = 0  # where that value starts in `out`
    opened: list[int] = []  # where each open bracket (with its function) starts

    def scale(factor: str) -> None:
        # Onto the value itself: 12 / 4.5 kΩ is 12 / (4.5 * 1000).
        out[begins:] = ["(", *out[begins:], factor, ")"]

    i = 0
    while i < len(tokens):
        kind, word = tokens[i]
        if kind == "number":
            if ended:
                return None
            begins = len(out)
            out.append(word)
            ended = True
        elif kind == "mark":
            if not ended:
                return None
            scale("*(pi/180)" if word == "°" else "/100")
        elif kind == "word":
            if word == "pi":
                if ended:
                    out.append("*")
                else:
                    begins = len(out)
                out.append("pi")
                ended = True
            elif word in _FUNCTIONS:
                if ended:
                    out.append("*")
                begins = len(out)
                out.append(word + ("_d" if degrees and word in ("sin", "cos", "tan") else ""))
                following = tokens[i + 1] if i + 1 < len(tokens) else None
                if following is None:
                    return None
                if following[0] == "number":  # sin 30°
                    turn = i + 2 < len(tokens) and tokens[i + 2] == ("mark", "°")
                    if turn and out[-1].endswith("_d"):
                        out[-1] = out[-1][:-2]
                    out.append(f"({following[1]}{'*(pi/180)' if turn else ''})")
                    i += 2 if turn else 1
                    ended = True
                elif following != ("op", "("):
                    return None
                else:
                    opened.append(begins)
                    out.append("(")
                    i += 1
                    ended = False
            else:
                factor = _unit(word)
                if factor is None or not ended:
                    return None
                if scaled and factor != 1.0:
                    scale(f"*{factor!r}")
                # The rest of a compound unit: m/s^2, N*m, kg m^2.
                while i + 1 < len(tokens):
                    if tokens[i + 1][1] in ("^", "**") and i + 2 < len(tokens):
                        step = 3 if tokens[i + 2][1] in ("-", "(") else 2
                        if step == 3 and tokens[i + 2][1] == "(":
                            while i + step < len(tokens) and tokens[i + step][1] != ")":
                                step += 1
                        i += step
                        continue
                    if tokens[i + 1][0] == "word" and _unit(tokens[i + 1][1]) is not None:
                        i += 1
                        continue
                    joined = tokens[i + 1][1] in ("/", "*") and i + 2 < len(tokens)
                    after = tokens[i + 2] if joined else ("", "")
                    if after[0] == "word" and _unit(after[1]) is not None:
                        i += 2
                        continue
                    break
        elif word == "(":
            if ended:
                out.append("*")
            opened.append(len(out))
            out.append("(")
            ended = False
        elif word == ")":
            if not ended or not opened:
                return None
            out.append(")")
            begins = opened.pop()
        else:
            out.append("**" if word == "^" else word)
            ended = False
        i += 1
    return "".join(out) if ended and not opened else None


_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_CALLS = {
    "sqrt": math.sqrt, "ln": math.log, "log": math.log10, "exp": math.exp,
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "sin_d": lambda x: math.sin(math.radians(x)),
    "cos_d": lambda x: math.cos(math.radians(x)),
    "tan_d": lambda x: math.tan(math.radians(x)),
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "arcsin": math.asin, "arccos": math.acos, "arctan": math.atan,
}


def _value(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _value(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id == "pi":
        return math.pi
    if isinstance(node, ast.UnaryOp):
        return _OPERATORS[type(node.op)](_value(node.operand))
    if isinstance(node, ast.BinOp):
        left, right = _value(node.left), _value(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 60:
                raise ValueError("too large a power")
            result = left ** right
            if isinstance(result, complex):
                raise ValueError("not a real number")
            return result
        return _OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1:
        return _CALLS[node.func.id](_value(node.args[0]))
    raise ValueError("not arithmetic")


def _worked_out(text: str) -> tuple[float | None, ...]:
    """The side's value read four ways: units scaled or dropped, angles in
    radians or degrees. All None when it is not a number."""
    values: list[float | None] = []
    for scaled in (True, False):
        for degrees in (False, True):
            written = _expression(text, scaled=scaled, degrees=degrees)
            try:
                value = _value(ast.parse(written, mode="eval")) if written else None
            except (ValueError, KeyError, ZeroDivisionError, OverflowError, SyntaxError,
                    RecursionError, MemoryError):
                value = None
            values.append(value if value is not None and math.isfinite(value) else None)
    return tuple(values)


def _rounded_to(text: str) -> float:
    """Half a unit in the last digit shown, when a side is one plain number."""
    match = re.fullmatch(r"\s*-?\d+(?:\.(\d+))?\s*[A-Za-zµΩ°%]*(?:/[A-Za-z]+)?\s*", text)
    return 0.55 * 10 ** -len(match.group(1) or "") if match else 0.0


def _agree(left: str, right: str, signs: bool = True) -> bool | None:
    """Whether two sides are the same number; None when either is not one."""
    a, b = _worked_out(left), _worked_out(right)
    if not signs:
        a, b = (tuple(v if v is None else abs(v) for v in side) for side in (a, b))
    pairs = [(x, y) for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    if not pairs:
        return None
    slack = max(_rounded_to(left), _rounded_to(right))
    for x, y in pairs:
        if abs(x - y) <= max(_CLOSE * max(abs(x), abs(y)), 1e-9):
            return True
    x, y = pairs[-1]  # as written, units dropped
    if abs(x - y) <= slack:
        return True
    if x == 0 or y == 0 or (x < 0) != (y < 0):
        return False
    # Off by a power of ten, or by 60 or 3.6: a unit, not a sum.
    ratio = abs(x / y)
    steps = math.log10(ratio)
    if abs(steps - round(steps)) < 0.007:
        return True
    return any(abs(ratio / f - 1) < _CLOSE or abs(ratio * f - 1) < _CLOSE for f in (3.6, 60, 3600))


# -- a whole solution ---------------------------------------------------------------

# "$10 = 10 × 200 = $2000" is money: no space stands inside the signs round a
# formula, and no digit right after them.
_MATH = re.compile(
    r"\$\$(.+?)\$\$|\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\d)|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL
)
_ASIDE = re.compile(r"\[[^\]]*\]|\*\*|__|`|✓|\((?:[MAB]\d?)\)")
_FENCED = re.compile(r"^[ \t>]*```.*?^[ \t>]*```[ \t]*$", re.MULTILINE | re.DOTALL)


def _chains(text: str) -> list[str]:
    """Every run of maths with an equals sign in it: what stands between
    dollar signs, and the lines that use none."""
    text = _FENCED.sub("", text)
    found = [next(g for g in m.groups() if g is not None) for m in _MATH.finditer(text)]
    found += _MATH.sub(" ; ", text).split("\n")
    pieces: list[str] = []
    for chunk in found:
        pieces += re.split(r"\\\\|\n|\\Rightarrow|\\implies|⇒|→|;", chunk)
    return [p for p in pieces if re.search(r"=|≈|\\approx|\\simeq", p)]


def _sides(chain: str) -> list[str]:
    plain = _plain(_ASIDE.sub(" ", chain)).replace("==", "=")
    sides = plain.split("=")
    # Words round the sum: "the current is 12/4" and "3 A, so it is small". And
    # the letter of a part or an option.
    first = re.split(r"[:,](?=\s)|\bis\b|(?:^|\s)\(?[A-Ha-h]\)\s", sides[0])
    last = re.split(
        r",(?=\s)|\.(?=\s|$)|\b(?:so|which|and|hence|as|because|for|per|to|in|from)\b", sides[-1],
    )
    return [first[-1], *sides[1:-1], last[0]] if len(sides) > 1 else sides


_RESTATED = re.compile(r"(?<=[\w%°Ω])\s+\([^()]*\)\s*$")


def _once(side: str) -> str:
    """"0.4 (40%)" says one number twice, and is not 0.4 times 40%."""
    return _RESTATED.sub("", side)


# "60 < 54, so go left". Two plain numbers, and not the ends of a formula.
_COMPARED = re.compile(
    r"(?<![\w.^/*+\-(])(-?\d+(?:\.\d+)?)\s*([<>])\s*(-?\d+(?:\.\d+)?)"
    r"(?![\w.]*[\w%]|\s*[-+*/^?=(])(?:\s*([A-Za-zµΩ%°]+))?"
)
# What is asked, supposed or denied is not claimed.
_SUPPOSED = re.compile(
    r"\b(?:if|is|whether|while|until|unless|when|not|never|check|compare|test)\W*$", re.IGNORECASE
)
_DENIED = re.compile(r"^\W*(?:no|not|false|fails|is (?:not|false|wrong)|does not)\b", re.IGNORECASE)


def _false_comparisons(text: str) -> list[str]:
    found = []
    for line in _plain(_FENCED.sub("", text)).split("\n"):
        for match in _COMPARED.finditer(line):
            one, sign, other, unit = match.groups()
            left, right = float(one), float(other)
            if (left < right if sign == "<" else left > right) or _unit(unit or "V") != 1:
                continue  # true, or 900 < 1 k
            after = line[match.end(3):]
            if not _SUPPOSED.search(line[:match.start()]) and not _DENIED.match(after):
                note = f"{one} {sign} {other} (it is not)"
                if note not in found:
                    found.append(note)
    return found


def doubtful(text: str, *, signs: bool = True) -> list[str]:
    """The sums in a solution that do not come out, each with what its left
    side gives, and the comparisons that do not hold. Empty when every one that
    can be read does. Without `signs` a lost minus is let pass: an elasticity is
    often given without it."""
    found = _false_comparisons(text or "")[:MAX_FOUND]
    for chain in _chains(text or ""):
        sides = _sides(chain)
        for left, right in zip(sides, sides[1:], strict=False):
            if _agree(left, right, signs) is False \
                    and _agree(_once(left), _once(right), signs) is False:
                value = next(v for v in _worked_out(left)[2:] if v is not None)
                line = " ".join(f"{left} = {right}".split())[:160]
                note = f"{line} (the left side comes to {value:.5g})"
                if note not in found:
                    found.append(note)
        if len(found) >= MAX_FOUND:
            break
    return found[:MAX_FOUND]


# -- results beside each other ----------------------------------------------------

ROUNDED = 0.02  # as far as rounding, or reading a graph, takes two right results apart


def _near(one: float, other: float, within: float = ROUNDED) -> bool:
    return abs(one - other) <= within * max(abs(one), abs(other))


@dataclass(frozen=True)
class Amount:
    value: float  # in the base unit: 0.002 for 2 mA
    unit: str  # the base unit, or the word after the number
    written: str

    def near(self, other: Amount, within: float = ROUNDED) -> bool:
        return self.unit == other.unit and _near(self.value, other.value, within)


# A number that stands by itself, and not inside a formula (468/19, 2x).
_AMOUNT = re.compile(
    r"(?<![\w.^/{(])([-−+]?\d+(?:\.\d+)?)\s*([A-Za-zΩµ%°€£$/²³]*)(?![\w.^/(*]|\s*[*/^])"
)


def amounts(text: str) -> list[Amount]:
    """The plain numbers of a result, each with its unit."""
    found = []
    for match in _AMOUNT.finditer(_plain(text)):
        number, word = match.groups()
        factor = _unit(word)
        scaled = factor not in (None, 1.0)
        found.append(Amount(
            float(number.replace("−", "-")) * (factor or 1.0), word[1:] if scaled else word,
            f"{number} {word}".strip(),
        ))
    return found


def same_amounts(one: str, other: str, within: float = ROUNDED) -> bool | None:
    """Whether two results are the same amounts: 24 V and 20 V are not, 6.55 V
    and 6.545 V are. None when a program cannot tell, as with formulas, words
    and units of another kind."""
    left, right = amounts(one), amounts(other)
    if not left or [a.unit for a in left] != [b.unit for b in right]:
        return None
    return all(a.near(b, within) for a, b in zip(left, right, strict=True))


_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def same_but_rounded(one: str, other: str) -> bool:
    """Whether two results are word for word the same and only rounded another
    way: 10 - 5e^(-t/1.5 ms) and 10 - 5e^(-t/1.485 ms)."""
    left, right = ("".join(_plain(text).split()).lower() for text in (one, other))
    return _NUMBER.sub("#", left) == _NUMBER.sub("#", right) and all(
        _near(float(a), float(b))
        for a, b in zip(_NUMBER.findall(left), _NUMBER.findall(right), strict=True)
    )


def comes_to(text: str, result: str) -> bool | None:
    """Whether one of the sums in a text comes to this result, whatever its unit
    is written as. None when there is no sum, or the result is not one number."""
    wanted, results = amounts(result), " ; ".join(_plain(text).split("=")[1:])
    written = [float(n) for n in _NUMBER.findall(results)]
    if len(wanted) != 1 or not written:
        return None
    [want] = wanted
    bare = float(_NUMBER.findall(want.written)[0])
    return any(_near(n, bare) for n in written) or any(
        _near(abs(a.value), abs(want.value)) for a in amounts(results)
    )


__all__ = ["Amount", "amounts", "comes_to", "doubtful", "same_amounts", "same_but_rounded"]
