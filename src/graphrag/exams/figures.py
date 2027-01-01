"""Figures in exam questions: written as text, checked here, drawn by the page.

A model cannot be trusted to draw, and nothing it writes may reach a browser
as markup. So a figure in a question is a few plain lines in a fenced block
that says what is in the picture, and our own code draws it
(`frontend/src/components/figures`):

    ```circuit             ```logic                  ```plot
    V1 a 0 12 V            Y = (A AND B) OR NOT C    x: time (s)
    R1 a b 1 kΩ            ```                       y: speed (m/s)
    R2 b 0 2 kΩ                                      line: (0,0) (4,20) (10,20)
    ```                                              ```

The same lines can be worked out. A circuit is solved by nodal analysis, a
logic expression gives its truth table, a line its slopes and area, a network
its shortest paths. Those results go to the examiner who checks the solution
(`exams.paper`), so the figure, the numbers and the marking scheme agree: the
step a language model is worst at is done by arithmetic instead.

Nothing here raises on bad input: a figure that cannot be read has `problems`.
"""

from __future__ import annotations

import cmath
import heapq
import math
import re
from dataclasses import dataclass, field, replace
from itertools import product

FENCE = re.compile(
    r"^(?P<indent>[ \t]*)```[ \t]*(?P<name>circuit|logic|plot|network)[ \t]*\n"
    r"(?P<body>.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)

MAX_LINES = 40

# -- quantities ---------------------------------------------------------------------

_PREFIX = {
    "T": 1e12, "G": 1e9, "Meg": 1e6, "M": 1e6, "k": 1e3, "K": 1e3, "": 1.0,
    "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12,
}
_UNIT = r"Ω|Ω|[Oo]hms?|V|A|F|H|W|S"
_QUANTITY = re.compile(
    rf"^([+\-−]?\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?)\s*(Meg|[TGMkKmuµμnp])?\s*(?:{_UNIT})?$"
)
_ANGLE = re.compile(r"∠\s*([+\-−]?\d+(?:\.\d+)?)\s*°?")
_FREQUENCY = re.compile(r"(\d+(?:\.\d+)?)\s*([kM]?)\s*Hz\b", re.IGNORECASE)
_ANGULAR = re.compile(r"(\d+(?:\.\d+)?)\s*(k?)\s*rad\s*/\s*s(?:ec)?\b", re.IGNORECASE)
# 10 cos(1000t + 30°)
_WAVE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(cos|sin)\s*\(\s*(\d+(?:\.\d+)?)\s*t\s*(?:([+\-−])\s*(\d+(?:\.\d+)?)\s*°?\s*)?\)",
    re.IGNORECASE,
)


def quantity(text: str) -> float | None:
    """"4.7 kΩ" -> 4700.0; None when it is not one plain number."""
    match = _QUANTITY.match((text or "").strip().replace(",", "."))
    if not match:
        return None
    return float(match.group(1).replace("−", "-")) * _PREFIX[match.group(2) or ""]


def shown(value: float, unit: str) -> str:
    """4700.0, "Ω" -> "4.7 kΩ", to four figures."""
    if abs(value) < 1e-12:
        return f"0 {unit}".strip()
    for factor, prefix in (
        (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"),
    ):
        if abs(value) >= factor * 0.99995:
            return f"{float(f'{value / factor:.4g}'):g} {prefix}{unit}".strip()
    return f"{value:.4g} {unit}".strip()


# -- circuits -----------------------------------------------------------------------

# What a part is, from the letters its name starts with. The page reads the
# same table (`frontend/src/lib/figures.ts`).
_KINDS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), kind)
    for pattern, kind in (
        (r"^LED", "led"),
        (r"^(?:LAMP|LP\d)", "lamp"),
        (r"^(?:LOAD|LDR)", "resistor"),
        (r"^VM\d*$", "voltmeter"),
        (r"^AM\d*$", "ammeter"),
        (r"^VD\d*$", "dependent voltage source"),
        (r"^ID\d*$", "dependent current source"),
        (r"^(?:SW|S\d*$)", "switch"),
        (r"^W\d*$", "wire"),
        (r"^R", "resistor"),
        (r"^C", "capacitor"),
        (r"^L", "inductor"),
        (r"^V", "voltage source"),
        (r"^[EB]", "battery"),
        (r"^I", "current source"),
        (r"^D", "diode"),
        (r"^Z", "impedance"),
        (r"^F", "fuse"),
        (r"^A", "ammeter"),
    )
)
GROUND = frozenset({"0", "gnd", "ground", "ref"})
_NODE = re.compile(r"^[A-Za-z0-9_+\-']{1,12}$")
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,11}$")
_SETTING = re.compile(r"^(?:f|freq|frequency|w|ω|omega|title|note)\s*[:=]", re.IGNORECASE)
_BARE_UNIT = re.compile(r"[pnuµμmkMG]?(?:V|A|Ω|[Oo]hms?|F|H)(?:\s|$)")
MAX_PARTS = 24


def part_kind(name: str) -> str:
    return next((kind for pattern, kind in _KINDS if pattern.search(name)), "box")


@dataclass(frozen=True)
class Part:
    """One component with two ends. For a source the first node is its
    positive side; a current source drives current from the first node,
    through itself, to the second."""

    name: str
    kind: str
    a: str
    b: str
    value: str = ""


@dataclass
class Circuit:
    parts: list[Part] = field(default_factory=list)
    omega: float | None = None  # rad/s, for an AC circuit
    problems: list[str] = field(default_factory=list)

    @property
    def nodes(self) -> list[str]:
        return list(dict.fromkeys(n for p in self.parts for n in (p.a, p.b)))

    @property
    def reference(self) -> str:
        """The node voltages are measured against: ground, or else the node
        most parts meet at, and of two alike the minus side of a source."""
        nodes = self.nodes
        named = next((n for n in nodes if n.lower() in GROUND), None)
        if named is not None or not nodes:
            return named or "0"
        minus = {p.b for p in self.parts if p.kind in ("voltage source", "battery")}
        meets = {n: sum((p.a == n) + (p.b == n) for p in self.parts) for n in nodes}
        return max(nodes, key=lambda n: (meets[n], n in minus))


def _omega(text: str) -> float | None:
    wave = _WAVE.search(text)
    if wave:
        return float(wave.group(3))
    found = _ANGULAR.search(text)
    if found:
        return float(found.group(1)) * (1e3 if found.group(2) else 1.0)
    found = _FREQUENCY.search(text)
    if found:
        scale = {"": 1.0, "k": 1e3, "m": 1e6}[found.group(2).lower()]
        return 2 * math.pi * float(found.group(1)) * scale
    return None


def read_circuit(body: str) -> Circuit:
    """A circuit from its lines, "R1 a b 1 kΩ" each."""
    circuit = Circuit()
    names: set[str] = set()
    for number, raw in enumerate(body.strip().split("\n")[:MAX_LINES], 1):
        line = re.split(r"\s(?:#|//|;)", raw, maxsplit=1)[0].strip().strip("-*").strip()
        if not line or line.startswith(("#", "//", ";")):
            continue
        if _SETTING.match(line):
            bare = re.match(r"^(?:w|ω|omega)\s*[:=]\s*(\d+(?:\.\d+)?)\s*$", line, re.IGNORECASE)
            circuit.omega = (float(bare.group(1)) if bare else _omega(line)) or circuit.omega
            continue
        words = line.replace(",", " ").split()
        name = words[0].rstrip(":")
        if (
            len(words) < 3 or not _NAME.match(name) or not all(_NODE.match(w) for w in words[1:3])
            or (part_kind(name) == "box" and not re.match(r"[A-Z]|.*\d", name))  # a sentence
        ):
            circuit.problems.append(
                f'line {number} ("{line[:60]}") is not "name node node value", such as R1 a b 1 kΩ'
            )
            continue
        a, b = (("0" if w.lower() in GROUND else w) for w in words[1:3])
        if a == b:
            circuit.problems.append(f"{name} has both ends on node {a}")
            continue
        if name.lower() in names:
            circuit.problems.append(f"{name} is used twice")
            continue
        names.add(name.lower())
        value = " ".join(words[3:])[:40]
        if b.isdigit() and b != "0" and _BARE_UNIT.match(value):  # in "V1 a 10 V" 10 is no node
            circuit.problems.append(
                f'line {number} ("{line[:60]}") names one node, and a part joins two: V1 a 0 10 V'
            )
            continue
        kind = part_kind(name)
        circuit.parts.append(Part(name, kind, a, b, value))
        if circuit.omega is None and kind in ("voltage source", "current source", "battery"):
            circuit.omega = _omega(value)
    if len(circuit.parts) < 2:
        circuit.problems.append("a circuit needs at least two parts")
    if len(circuit.parts) > MAX_PARTS:
        circuit.problems.append(f"more than {MAX_PARTS} parts is too many to draw")
    loose = _unreachable(circuit)
    if loose:
        circuit.problems.append("not connected to the rest: node " + ", ".join(sorted(loose)))
    return circuit


def _unreachable(circuit: Circuit) -> set[str]:
    nodes = circuit.nodes
    if not nodes:
        return set()
    seen, queue = {nodes[0]}, [nodes[0]]
    while queue:
        here = queue.pop()
        for p in circuit.parts:
            for near, far in ((p.a, p.b), (p.b, p.a)):
                if near == here and far not in seen:
                    seen.add(far)
                    queue.append(far)
    return set(nodes) - seen


_SHORT, _OPEN = "short", "open"


def _element(part: Part, omega: float | None):
    """("z", impedance), ("e", volts), ("i", amps), "short", "open", or None
    when the part's value is not known."""
    kind, value = part.kind, re.sub(r"^[A-Za-z]\w*\s*=\s*", "", part.value.strip())
    if kind in ("wire", "ammeter", "fuse"):
        return _SHORT
    if kind == "voltmeter":
        return _OPEN
    if kind == "switch":
        state = value.lower()
        return _OPEN if "open" in state else _SHORT if "closed" in state else None
    if kind in ("voltage source", "battery", "current source"):
        kind = "i" if kind == "current source" else "e"
        wave = _WAVE.search(value)
        if wave:
            size, turn = float(wave.group(1)), float(wave.group(5) or 0)
            turn = -turn if wave.group(4) in ("-", "−") else turn
            turn -= 90 if wave.group(2).lower() == "sin" else 0
            scale = _PREFIX["m"] if re.search(r"\)\s*m[AV]\b", value) else 1.0
            return (kind, cmath.rect(size * scale, math.radians(turn)))
        phase = _ANGLE.search(value)
        plain = _ANGLE.sub(" ", _ANGULAR.sub(" ", _FREQUENCY.sub(" ", value)))
        plain = re.sub(r"\b(?:DC|AC|rms|peak)\b", " ", plain, flags=re.IGNORECASE)
        number = quantity(" ".join(plain.split()))
        if number is None:
            return None
        if phase is not None or omega is not None:
            angle = float(phase.group(1).replace("−", "-")) if phase else 0.0
            number = cmath.rect(number, math.radians(angle))
        return (kind, number)
    number = quantity(re.sub(r"\([^)]*\)", "", value)) if kind != "impedance" else None
    if kind == "resistor":
        return ("z", number) if number else None
    if kind == "capacitor":
        if omega is None:
            return _OPEN  # DC, once it has settled
        return ("z", 1 / (1j * omega * number)) if number else None
    if kind == "inductor":
        if omega is None:
            return _SHORT
        return ("z", 1j * omega * number) if number else None
    if kind == "impedance":
        compact = value.replace(" ", "").replace("Ω", "").replace("Ω", "").replace("i", "j")
        compact = re.sub(r"j(\d+(?:\.\d+)?)", r"\1j", compact)
        try:
            parsed = complex(compact)
        except ValueError:
            return None
        return ("z", parsed) if parsed else None
    return None  # a diode, a dependent source, a box: not linear, or not known


@dataclass
class _Solved:
    volts: dict[str, complex]
    amps: dict[str, complex]


def _analyse(circuit: Circuit, *, without: str = "", dead: bool = False,
             inject: tuple[str, str] | None = None) -> _Solved | None:
    """Modified nodal analysis. `without` leaves one part out, `dead` switches
    every source off, `inject` drives one ampere into the first node and out of
    the second (together they give an equivalent resistance)."""
    import numpy as np

    parts = [p for p in circuit.parts if p.name != without]
    elements = []
    for part in parts:
        element = _element(part, circuit.omega)
        if element is None:
            return None
        if dead and isinstance(element, tuple) and element[0] in ("e", "i"):
            element = _SHORT if element[0] == "e" else _OPEN
        elements.append(element)
    ref = circuit.reference
    nodes = [n for n in circuit.nodes if n != ref]
    index = {n: i for i, n in enumerate(nodes)}
    branches = [
        i for i, e in enumerate(elements) if e == _SHORT or (isinstance(e, tuple) and e[0] == "e")
    ]
    size = len(nodes) + len(branches)
    matrix = np.zeros((size, size), dtype=complex)
    right = np.zeros(size, dtype=complex)

    def push(node: str, amps: complex) -> None:
        if node in index:
            right[index[node]] += amps

    for part, element in zip(parts, elements, strict=True):
        if isinstance(element, tuple) and element[0] == "z":
            g = 1 / element[1]
            for x, y in ((part.a, part.b), (part.b, part.a)):
                if x in index:
                    matrix[index[x], index[x]] += g
                    if y in index:
                        matrix[index[x], index[y]] -= g
        elif isinstance(element, tuple) and element[0] == "i":
            push(part.a, -element[1])
            push(part.b, element[1])
    for k, i in enumerate(branches):
        row = len(nodes) + k
        for node, sign in ((parts[i].a, 1), (parts[i].b, -1)):
            if node in index:
                matrix[index[node], row] += sign
                matrix[row, index[node]] += sign
        element = elements[i]
        right[row] = element[1] if isinstance(element, tuple) else 0
    if inject:
        push(inject[0], 1)
        push(inject[1], -1)
    if size == 0:
        return None
    try:
        if np.linalg.cond(matrix) > 1e13:
            return None  # a floating node, or two sources that contradict each other
        x = np.linalg.solve(matrix, right)
    except np.linalg.LinAlgError:
        return None
    volts = {n: complex(x[i]) for n, i in index.items()}
    volts[ref] = 0j
    amps: dict[str, complex] = {}
    for i, (part, element) in enumerate(zip(parts, elements, strict=True)):
        across = volts[part.a] - volts[part.b]
        if i in branches:
            amps[part.name] = complex(x[len(nodes) + branches.index(i)])
        elif element == _OPEN:
            amps[part.name] = 0j
        elif element[0] == "z":
            amps[part.name] = across / element[1]
        else:
            amps[part.name] = complex(element[1])
    return _Solved(volts, amps)


def _phasor(value: complex, unit: str, ac: bool) -> str:
    if not ac:
        return shown(value.real, unit)
    size = abs(value)
    if size < 1e-12:
        return f"0 {unit}"
    turn = round(math.degrees(cmath.phase(value)), 6) + 0.0  # no "-0"
    return f"{shown(size, unit)} ∠{turn:.4g}°"


def _load(circuit: Circuit) -> tuple[str, str, str] | None:
    """Where an equivalent circuit would be asked for: across the load (RL, or
    the one part whose value is the unknown), or at the open terminals."""
    unknown = [p for p in circuit.parts if p.value.strip() in ("?", "x", "X")]
    loads = [p for p in circuit.parts if re.fullmatch(r"[RZ]_?L(?:OAD)?", p.name, re.IGNORECASE)]
    if len(unknown) == 1:
        return unknown[0].name, unknown[0].a, unknown[0].b
    if len(loads) == 1 and not unknown:
        return loads[0].name, loads[0].a, loads[0].b
    ends = [n for n in circuit.nodes if sum((p.a == n) + (p.b == n) for p in circuit.parts) == 1]
    ref = circuit.reference
    free = [n for n in ends if n != ref]
    if not unknown and len(free) == 1:
        return "", free[0], ref
    if not unknown and len(free) == 2:
        return "", free[0], free[1]
    return None


def circuit_facts(circuit: Circuit) -> str:
    """The circuit worked out: voltages, currents, power, the equivalent seen
    by its load, its time constant. "" when it cannot be (an unknown value, a
    diode). With a switch in it, on both sides of the moment it is thrown."""
    if circuit.problems:
        return ""
    switches = [p for p in circuit.parts if p.kind == "switch"]
    if len(switches) != 1:
        return _worked(circuit)
    found = []
    for state in ("open", "closed"):
        facts = _worked(Circuit(
            [replace(p, value=state) if p is switches[0] else p for p in circuit.parts],
            circuit.omega,
        ))
        if facts:
            found.append(f"With {switches[0].name} {state}:\n{facts}")
    return "\n".join(found)


def _seen_from(circuit: Circuit, name: str, a: str, b: str) -> complex | None:
    """What two nodes see with one part taken out and the sources off."""
    seen = _analyse(circuit, without=name, dead=True, inject=(a, b))
    return None if seen is None else seen.volts.get(a, 0j) - seen.volts.get(b, 0j)


def _time_constant(circuit: Circuit, store: Part) -> tuple[complex, float] | None:
    """The resistance a lone capacitor or inductor sees, and its RC or L/R."""
    size = quantity(re.sub(r"\([^)]*\)", "", store.value))
    into = _seen_from(circuit, store.name, store.a, store.b)
    if not size or into is None or into.real <= 1e-9:
        return None
    return into, into.real * size if store.kind == "capacitor" else size / into.real


def _worked(circuit: Circuit) -> str:
    ac = circuit.omega is not None
    lines: list[str] = []
    stores = [] if ac else [p for p in circuit.parts if p.kind in ("capacitor", "inductor")]
    found = _time_constant(circuit, stores[0]) if len(stores) == 1 else None
    after = ""
    if found is not None:
        lines.append(
            f"{stores[0].name} sees {shown(found[0].real, 'Ω')}, so the time constant is "
            f"{shown(found[1], 's')}."
        )
        after = f", which takes about {shown(5 * found[1], 's')}"
    solved = _analyse(circuit)
    if solved is not None:
        ref = circuit.reference
        if stores:
            # Said in full, or a question that calls a capacitor charged after
            # two time constants is believed.
            lines.append(
                f"The values below hold only once everything has settled{after}; before that "
                "they are wrong:"
            )
        lines.append(
            f"Node voltages against node {ref}: " + ", ".join(
                f"{n} = {_phasor(v, 'V', ac)}" for n, v in solved.volts.items() if n != ref
            )
        )
        lines.append("Through each part, from its first node to its second:")
        for part in circuit.parts:
            amps = solved.amps[part.name]
            across = solved.volts[part.a] - solved.volts[part.b]
            row = f"- {part.name}: {_phasor(amps, 'A', ac)}, {_phasor(across, 'V', ac)} across it"
            if not ac:
                power = (across * amps).real
                if part.kind in ("voltage source", "battery", "current source"):
                    row += f", {'delivers' if power < 0 else 'absorbs'} {shown(abs(power), 'W')}"
                elif part.kind == "resistor":
                    row += f", {shown(power, 'W')}"
            lines.append(row)
    place = _load(circuit)
    if place is not None:
        name, a, b = place
        open_circuit = _analyse(circuit, without=name)
        into = _seen_from(circuit, name, a, b)
        if open_circuit is not None and into is not None:
            across = open_circuit.volts.get(a, 0j) - open_circuit.volts.get(b, 0j)
            where = f"Seen by {name}" if name else f"At the open terminals {a} and {b}"
            line = (
                f"{where}: open-circuit voltage {_phasor(across, 'V', ac)}, "
                f"equivalent {'impedance' if ac else 'resistance'} {_phasor(into, 'Ω', ac)}"
            )
            if not ac and into.real > 1e-9:
                most = abs(across) ** 2 / (4 * into.real)
                line += (
                    f"; the most power a load can take there is {shown(most, 'W')}, "
                    f"at {shown(into.real, 'Ω')}"
                )
            lines.append(line)
    return "\n".join(lines)


# -- logic --------------------------------------------------------------------------

_LOGIC_TOKEN = re.compile(r"\s*(?:([A-Za-z][A-Za-z0-9_]{0,11})|([()'!~&|^+*·¬⊕]))")
_GATES = ("AND", "OR", "NOT", "XOR", "NAND", "NOR", "XNOR")
_SYMBOLS = {"!": "NOT", "~": "NOT", "¬": "NOT", "&": "AND", "*": "AND", "·": "AND",
            "|": "OR", "+": "OR", "^": "XOR", "⊕": "XOR"}
MAX_INPUTS = 5


@dataclass
class Logic:
    """Outputs in order, each as its name and an expression tree:
    a signal's name, or (gate, input, ...)."""

    outputs: list[tuple[str, object]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def inputs(self) -> list[str]:
        made = {name for name, _ in self.outputs}
        found: list[str] = []

        def walk(node: object) -> None:
            if isinstance(node, str):
                if node not in made and node not in found:
                    found.append(node)
            elif isinstance(node, tuple):
                for child in node[1:]:
                    walk(child)

        for _, tree in self.outputs:
            walk(tree)
        return sorted(found)


def _tokens(text: str) -> list[str] | None:
    out: list[str] = []
    at = 0
    while at < len(text):
        if text[at:].strip() == "":
            break
        match = _LOGIC_TOKEN.match(text, at)
        if not match:
            return None
        word = match.group(1)
        out.append(word.upper() if word and word.upper() in _GATES else word or match.group(2))
        at = match.end()
    return out


class _LogicReader:
    """OR, NOR bind loosest, then XOR, XNOR, then AND, NAND, then NOT."""

    _LEVELS = (("OR", "NOR"), ("XOR", "XNOR"), ("AND", "NAND"))

    def __init__(self, tokens: list[str]) -> None:
        self.tokens, self.at = [_SYMBOLS.get(t, t) for t in tokens], 0

    def peek(self) -> str | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def read(self) -> object:
        tree = self.level(0)
        if self.peek() is not None:
            raise ValueError(f'unexpected "{self.peek()}"')
        return tree

    def level(self, n: int) -> object:
        if n == len(self._LEVELS):
            return self.unary()
        left = self.level(n + 1)
        while self.peek() in self._LEVELS[n]:
            gate = self.tokens[self.at]
            self.at += 1
            right = self.level(n + 1)
            if isinstance(left, tuple) and left[0] == gate and gate in ("AND", "OR", "XOR"):
                left = (*left, right)  # one gate with three inputs, not two gates
            else:
                left = (gate, left, right)
        return left

    def unary(self) -> object:
        token = self.peek()
        if token is None:
            raise ValueError("it ends too early")
        self.at += 1
        if token == "NOT":
            node: object = ("NOT", self.unary())
        elif token == "(":
            node = self.level(0)
            if self.peek() != ")":
                raise ValueError("a bracket is not closed")
            self.at += 1
        elif token in _GATES or token in ")'":
            raise ValueError(f'unexpected "{token}"')
        else:
            node = token
        while self.peek() == "'":  # A' is NOT A
            self.at += 1
            node = ("NOT", node)
        return node


def read_logic(body: str) -> Logic:
    """Gates from lines such as "Y = (A AND B) OR NOT C"."""
    logic = Logic()
    for number, raw in enumerate(body.strip().split("\n")[:MAX_LINES], 1):
        line = raw.strip().strip("-").strip()
        if not line or line.startswith(("#", "//")):
            continue
        name, equals, expression = line.partition("=")
        name = name.strip()
        if not equals or not _NAME.match(name) or name.upper() in _GATES:
            logic.problems.append(f'line {number} is not "output = expression"')
            continue
        tokens = _tokens(expression)
        try:
            if not tokens:
                raise ValueError("it is not a logic expression")
            logic.outputs.append((name, _LogicReader(tokens).read()))
        except (ValueError, RecursionError) as exc:
            logic.problems.append(f"line {number}: {exc}")
    if not logic.outputs and not logic.problems:
        logic.problems.append("no output is given")
    return logic


def _holds(node: object, signals: dict[str, bool]) -> bool:
    if isinstance(node, str):
        return signals[node]
    assert isinstance(node, tuple)
    gate, values = node[0], [_holds(child, signals) for child in node[1:]]
    if gate == "NOT":
        return not values[0]
    if gate in ("AND", "NAND"):
        return all(values) != (gate == "NAND")
    if gate in ("OR", "NOR"):
        return any(values) != (gate == "NOR")
    return (sum(values) % 2 == 1) != (gate == "XNOR")


def logic_facts(logic: Logic) -> str:
    """The truth table, one row per line."""
    inputs = logic.inputs
    if logic.problems or not 1 <= len(inputs) <= MAX_INPUTS:
        return ""
    names = [name for name, _ in logic.outputs]
    rows = [" ".join(inputs) + " | " + " ".join(names)]
    for bits in product((False, True), repeat=len(inputs)):
        signals = dict(zip(inputs, bits, strict=True))
        try:
            for name, tree in logic.outputs:
                signals[name] = _holds(tree, signals)
        except KeyError:  # an output used before it is made
            return ""
        rows.append(
            " ".join(str(int(signals[n])) for n in inputs)
            + " | " + " ".join(str(int(signals[n])) for n in names)
        )
    return "Truth table:\n" + "\n".join(rows)


# -- plots --------------------------------------------------------------------------

_SERIES = re.compile(r"^(line|curve|points|bars)\b\s*([^:]*):\s*(.+)$", re.IGNORECASE)
_AXIS = re.compile(r"^(x|y|title)\s*:\s*(.+)$", re.IGNORECASE)
_NUMBER = r"[+\-−]?\d+(?:\.\d+)?"
_POINT = re.compile(rf"\(\s*({_NUMBER})\s*[,;]\s*({_NUMBER})\s*\)")
_BAR = re.compile(rf"([^,:=]+?)\s*[=: ]\s*({_NUMBER})\s*(?:,|$)")
# "velocity (m/s)"; what stands right behind a name, as in v(t), is no unit.
_AXIS_UNIT = re.compile(r"(?:^|\s)[(\[]([^()\[\]]{1,14})[)\]]")


@dataclass
class Series:
    form: str  # line, curve, points, bars
    label: str
    points: list[tuple[float | str, float]]


@dataclass
class Plot:
    x: str = ""
    y: str = ""
    title: str = ""
    series: list[Series] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def read_plot(body: str) -> Plot:
    plot = Plot()
    for number, raw in enumerate(body.strip().split("\n")[:MAX_LINES], 1):
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        axis = _AXIS.match(line)
        if axis:
            setattr(plot, axis.group(1).lower(), axis.group(2).strip()[:80])
            continue
        series = _SERIES.match(line)
        if not series:
            plot.problems.append(f'line {number} is not "x: ...", "y: ..." or "line: (0,0) (1,2)"')
            continue
        form, label, data = series.group(1).lower(), series.group(2), series.group(3)
        data, *note = re.split(r"\s(?://|#)", data, maxsplit=1)
        label = (label.strip() or "".join(note).strip())[:40]  # "line: (0,40) (9,4) // demand"
        points: list[tuple[float | str, float]]
        if form == "bars":
            points = [(m.group(1).strip()[:24], _float(m.group(2))) for m in _BAR.finditer(data)]
        else:
            points = [(_float(m.group(1)), _float(m.group(2))) for m in _POINT.finditer(data)]
        if len(points) < 2:
            plot.problems.append(f"line {number} needs at least two points")
            continue
        plot.series.append(Series(form, label, points[:200]))
    if not plot.series and not plot.problems:
        plot.problems.append("nothing is plotted")
    forms = [s.form for s in plot.series]
    if any(forms.count(s.form) > 1 and not s.label for s in plot.series):  # as below
        plot.problems.append("several lines, and not all have a name: line Demand: (0,40) (9,4)")
    if plot.series and not (plot.x and plot.y):
        plot.problems.append("both axes need a name and a unit (x: time (s), y: speed (m/s))")
    # 100 V and 5 A on one axis leave the current flat on the floor. The page
    # draws such plots all the same, so this is only said here, to their writer.
    if len(set(_AXIS_UNIT.findall(plot.y))) > 1:
        plot.problems.append(
            f'the y axis carries two quantities ("{plot.y}"): write a plot block for each'
        )
    return plot


def _float(text: str) -> float:
    return float(text.replace("−", "-"))


def plot_facts(plot: Plot) -> str:
    """Slopes and areas of the straight-line graphs."""
    if plot.problems:
        return ""
    lines: list[str] = []
    for series in plot.series:
        points = [(x, y) for x, y in series.points if isinstance(x, float)]
        # More points than this sample a curve, and a curve has no such slopes.
        if series.form != "line" or not 2 <= len(points) <= 7:
            continue
        if any(b[0] <= a[0] for a, b in zip(points, points[1:], strict=False)):
            continue
        name = series.label or "the line"
        slopes, areas = [], []
        for (x1, y1), (x2, y2) in zip(points, points[1:], strict=False):
            slopes.append(f"{x1:g} to {x2:g}: {(y2 - y1) / (x2 - x1):.4g}")
            areas.append((y1 + y2) / 2 * (x2 - x1))
        lines.append(f"Slopes of {name}, by x: " + "; ".join(slopes))
        lines.append(
            f"Area between {name} and the x axis, piece by piece (negative below it): "
            + ", ".join(f"{a:.4g}" for a in areas) + f"; in all {sum(areas):.4g}"
        )
    return "\n".join(lines)


# -- networks -----------------------------------------------------------------------

_EDGE = re.compile(
    r"^([A-Za-z0-9_]{1,12})\s*(->|→|--|-|–|—)\s*([A-Za-z0-9_]{1,12})"
    r"(?:\s*[:,]\s*|\s+|$)([^\s].{0,15})?$"
)
_NOBODY = re.compile(r"(?:null|none|nil|empty)$", re.IGNORECASE)  # "7 -> null": no child
_START = re.compile(r"^(?:start|from|source)\s*[:=]\s*([A-Za-z0-9_]{1,12})\s*$", re.IGNORECASE)
_ALONE = re.compile(r"[A-Za-z]{1,2}|[A-Za-z]?\d{1,4}")
MAX_EDGES = 30


@dataclass(frozen=True)
class Edge:
    """One line of a network. Its label is a weight (4) or, in a state
    diagram, what moves it from one state to the next (0, 1, a/b)."""

    a: str
    b: str
    label: str = ""
    directed: bool = False

    @property
    def weight(self) -> float | None:
        plain = self.label.replace("−", "-")
        return float(plain) if re.fullmatch(_NUMBER, plain) else None


@dataclass
class Network:
    edges: list[Edge] = field(default_factory=list)
    start: str = ""
    problems: list[str] = field(default_factory=list)
    alone: list[str] = field(default_factory=list)  # nodes on a line of their own

    @property
    def nodes(self) -> list[str]:
        ends = (n for e in self.edges for n in (e.a, e.b))
        return list(dict.fromkeys((*ends, *self.alone)))


def read_network(body: str) -> Network:
    network = Network()
    for number, raw in enumerate(body.strip().split("\n")[:MAX_LINES], 1):
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        start = _START.match(line)
        if start:
            network.start = start.group(1)
            continue
        if _ALONE.fullmatch(line):  # a tree with one key in it
            network.alone.append(line)
            continue
        edge = _EDGE.match(line)
        directed = bool(edge) and edge.group(2) in ("->", "→")
        if not edge or (edge.group(1) == edge.group(3) and not directed):
            network.problems.append(f'line {number} is not "A - B 4" or "A -> B 4"')
            continue
        label = (edge.group(4) or "").strip()
        if label.startswith(("-", "→")) and not re.fullmatch(_NUMBER, label):
            network.problems.append(
                f"line {number} holds more than one link. The chains of a hash table and other "
                "lists are rows of a Markdown table, and no network"
            )
        elif not (directed and _NOBODY.match(edge.group(3))):
            network.edges.append(Edge(edge.group(1), edge.group(3), label, directed))
    if not network.nodes:
        network.problems.append("a network needs at least one edge")
    if len(network.edges) > MAX_EDGES:
        network.problems.append(f"more than {MAX_EDGES} edges is too many to draw")
    if network.start and network.nodes and network.start not in network.nodes:
        network.problems.append(f"the start, {network.start}, is not in the network")
    return network


def network_facts(network: Network) -> str:
    """Shortest distances from the start and, for an undirected network, the
    weight of a minimum spanning tree."""
    weights = [e.weight for e in network.edges]
    if network.problems or not weights or any(w is None or w < 0 for w in weights):
        return ""
    if 0 in weights and set(weights) <= {0, 1}:  # what a machine reads, or a code's bits
        return ""
    edges = [(e.a, e.b, float(e.weight or 0), e.directed) for e in network.edges]
    lines: list[str] = []
    near: dict[str, list[tuple[str, float]]] = {n: [] for n in network.nodes}
    for a, b, weight, directed in edges:
        near[a].append((b, weight))
        if not directed:
            near[b].append((a, weight))
    start = network.start or network.nodes[0]
    best: dict[str, float] = {start: 0.0}
    via: dict[str, str] = {}
    queue = [(0.0, start)]
    while queue:
        far, node = heapq.heappop(queue)
        if far > best.get(node, math.inf):
            continue
        for other, weight in near[node]:
            if far + weight < best.get(other, math.inf):
                best[other], via[other] = far + weight, node
                heapq.heappush(queue, (far + weight, other))

    def path(node: str) -> str:
        steps = [node]
        while steps[-1] in via:
            steps.append(via[steps[-1]])
        return "-".join(reversed(steps))

    # Nearest first: the order in which Dijkstra's algorithm takes them.
    others = sorted((n for n in network.nodes if n != start), key=lambda n: best.get(n, math.inf))
    lines.append(f"Shortest distances from {start}, nearest first: " + ", ".join(
        f"{n} = {best[n]:g} ({path(n)})" if n in best else f"{n} cannot be reached"
        for n in others
    ))
    if not any(directed for *_, directed in edges):
        group = {n: n for n in network.nodes}

        def root(n: str) -> str:
            while group[n] != n:
                n = group[n]
            return n

        total, used = 0.0, []
        for a, b, weight, _ in sorted(edges, key=lambda e: e[2]):
            if root(a) != root(b):
                group[root(a)] = root(b)
                total += weight
                used.append(f"{a}-{b}")
        if len({root(n) for n in network.nodes}) == 1:
            lines.append(
                f"A minimum spanning tree weighs {total:g} (one such tree: {', '.join(used)})"
            )
    return "\n".join(lines)


# -- every figure in a question -----------------------------------------------------

_READERS = {
    "circuit": (read_circuit, circuit_facts),
    "logic": (read_logic, logic_facts),
    "plot": (read_plot, plot_facts),
    "network": (read_network, network_facts),
}


@dataclass(frozen=True)
class Figure:
    name: str
    body: str
    problems: tuple[str, ...]
    facts: str


def figures(text: str) -> list[Figure]:
    """Every figure in a question, read and worked out."""
    found: list[Figure] = []
    for match in FENCE.finditer((text or "").replace("\r\n", "\n")):
        name = match["name"].lower()
        read, facts = _READERS[name]
        drawing = read(match["body"])
        found.append(Figure(
            name, match["body"].strip(), tuple(drawing.problems[:4]), facts(drawing),
        ))
    return found


def worked_out(text: str) -> str:
    """What a program works out from the figures in a question."""
    return "\n\n".join(f.facts for f in figures(text) if f.facts)


__all__ = [
    "Circuit",
    "Edge",
    "Figure",
    "circuit_facts",
    "figures",
    "logic_facts",
    "network_facts",
    "part_kind",
    "plot_facts",
    "quantity",
    "read_circuit",
    "read_logic",
    "read_network",
    "read_plot",
    "shown",
    "worked_out",
]
