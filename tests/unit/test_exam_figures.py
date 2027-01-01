"""Figures in exam questions, read and worked out by a program
(graphrag/exams/figures.py), and sums done again (graphrag/exams/arithmetic.py).

These are what a model's solution is held against, so each expected value here
was worked out by hand."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphrag.exams import prompts
from graphrag.exams.arithmetic import doubtful
from graphrag.exams.figures import (
    _KINDS,
    figures,
    part_kind,
    quantity,
    read_circuit,
    read_network,
    read_plot,
    shown,
    worked_out,
)


def _drawn(name: str, body: str):
    [figure] = figures(f"Look at this.\n\n```{name}\n{body}\n```\n\n(a) Solve it. [4]")
    return figure


# -- quantities ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [("4.7 kΩ", 4700), ("100 μF", 1e-4), ("30mH", 0.03), ("12 V", 12), ("1e3 ohm", 1000),
     ("2 MΩ", 2e6), ("−5 A", -5), ("?", None), ("about 5", None), ("", None)],
)
def test_quantities_are_read_with_their_prefix(text, value):
    got = quantity(text)
    assert got is None if value is None else got == pytest.approx(value)


def test_quantities_are_shown_the_way_people_write_them():
    assert shown(4700, "Ω") == "4.7 kΩ"
    assert shown(0.00132, "A") == "1.32 mA"
    assert shown(0, "V") == "0 V"


def test_a_part_is_known_by_its_name():
    kinds = {name: part_kind(name) for name in
             ("R1", "RL", "C2", "L1", "LED1", "V1", "I1", "S1", "AM1", "VM", "E", "D1", "Z3")}
    assert kinds == {
        "R1": "resistor", "RL": "resistor", "C2": "capacitor", "L1": "inductor", "LED1": "led",
        "V1": "voltage source", "I1": "current source", "S1": "switch", "AM1": "ammeter",
        "VM": "voltmeter", "E": "battery", "D1": "diode", "Z3": "impedance",
    }


# -- circuits --------------------------------------------------------------------------


def test_the_page_draws_the_parts_the_server_solves():
    page = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "figures.ts"
    table = re.search(
        r"const KINDS[^=]*= \[\n(.*?)\n\];", page.read_text(encoding="utf-8"), re.DOTALL
    ).group(1)
    drawn = re.findall(r'\[/(.+)/i, "([^"]+)"\]', table)
    assert drawn == [(pattern.pattern, kind) for pattern, kind in _KINDS]


def test_a_circuit_is_solved():
    # 2k in parallel with 4k is 4/3 k; 12 V over 1k + 4/3 k leaves 48/7 V on node b.
    facts = _drawn("circuit", "V1 a 0 12 V\nR1 a b 1 kΩ\nR2 b 0 2 kΩ\nRL b 0 4 kΩ").facts
    assert "b = 6.857 V" in facts
    assert "R2: 3.429 mA" in facts
    assert "V1: -5.143 mA, 12 V across it, delivers 61.71 mW" in facts


def test_the_equivalent_seen_by_the_load_is_worked_out():
    """The mistake this is here for: with the load taken out of a series
    circuit nothing flows, so the whole 20 V stands at the terminals. Two
    models in a row divided it between the resistors."""
    facts = _drawn("circuit", "V1 a 0 20 V\nR1 a b 5 Ω\nR2 b c 5 Ω\nRL c 0 ?").facts
    assert "open-circuit voltage 20 V, equivalent resistance 10 Ω" in facts
    assert "the most power a load can take there is 10 W" in facts


def test_a_switch_is_worked_out_on_both_sides():
    facts = _drawn("circuit", "V1 a 0 12 V\nS a b open\nR1 b c 50 kΩ\nC1 c 0 100 μF").facts
    assert "With S closed:" in facts
    assert "C1 sees 50 kΩ, so the time constant is 5 s" in facts
    # Said with the values, or a capacitor is called charged after two of them.
    assert "only once everything has settled, which takes about 25 s" in facts


def test_an_inductor_has_a_time_constant_too():
    facts = _drawn("circuit", "V1 a 0 24 V\nR1 a b 6 Ω\nL1 b 0 30 mH").facts
    assert "L1 sees 6 Ω, so the time constant is 5 ms" in facts
    assert "L1: 4 A" in facts


def test_an_ac_circuit_is_solved_with_phasors():
    # 3 Ω and j4 Ω: 10 V gives 2 A at -53.13°.
    facts = _drawn("circuit", "V1 a 0 10 V 1000 rad/s\nR1 a b 3 Ω\nL1 b 0 4 mH").facts
    assert "R1: 2 A ∠-53.13°" in facts
    assert "a = 10 V ∠0°" in facts  # and not "∠-0°"


def test_what_cannot_be_worked_out_is_left_out():
    assert _drawn("circuit", "V1 a 0 12 V\nR1 a b 1 kΩ\nD1 b 0").facts == ""
    assert _drawn("circuit", "V1 a 0 12 V\nR1 a b ?\nR2 b 0 ?").facts == ""


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("V1 a 0 12 V\nR1 a a 1 kΩ", "both ends"),
        ("V1 a 0 12 V\nR1 a 0 1 kΩ\nR1 a 0 2 kΩ", "used twice"),
        ("V1 a 0 12 V\nR1 b c 1 kΩ", "not connected"),
        ("V1 a 0 12 V\nthe resistor is between a and b", "is not"),
        ("V1 a 0 12 V", "at least two parts"),
        ("V1 a 10 V\nR1 a 0 1 kΩ\nR2 a 0 1 kΩ", "names one node"),  # 10 is no node
    ],
)
def test_a_circuit_that_cannot_be_drawn_says_why(body, said):
    figure = _drawn("circuit", body)
    assert any(said in p for p in figure.problems)
    assert figure.facts == ""


def test_nodes_may_have_numbers():
    assert not read_circuit("V1 1 0 10 V\nR1 1 2 5 Ω\nR2 2 0 5 kΩ\nS1 2 0 open").problems


def test_ground_has_many_names_and_lines_may_carry_comments():
    circuit = read_circuit("# the supply\nV1 a GND 12 V  # battery\nR1, a, gnd, 6 Ω")
    assert not circuit.problems
    assert [(p.a, p.b) for p in circuit.parts] == [("a", "0"), ("a", "0")]


# -- logic, plots, networks --------------------------------------------------------------


def test_gates_give_their_truth_table():
    facts = _drawn("logic", "Y = (A AND B) OR NOT C").facts
    rows = [line.replace("|", " ").split() for line in facts.splitlines()]
    assert ["1", "1", "1", "1"] in rows  # A B C Y
    assert ["0", "0", "1", "0"] in rows
    assert _drawn("logic", "Y = (A AND").problems


def test_a_straight_line_graph_gives_slopes_and_areas():
    facts = _drawn(
        "plot", "x: time (s)\ny: velocity (m/s)\nline: (0,0) (4,20) (10,20) (14,0)"
    ).facts
    assert "0 to 4: 5; 4 to 10: 0; 10 to 14: -5" in facts
    assert "40, 120, 40; in all 200" in facts


def test_a_plot_shows_one_quantity():
    plot = "x: time (ms)\ny: {y}\ncurve v: (0,0) (5,100)\ncurve i: (0,0) (5,5)"
    [problem] = read_plot(plot.format(y="voltage (V) and current (A)")).problems
    assert "a plot block for each" in problem
    for fine in ("voltage (V)", "v(t) (V)", "price (USD per kg)", "f(x)"):
        assert read_plot(plot.format(y=fine)).problems == []


def test_a_comparison_that_does_not_hold_is_found():
    """"60 < 54 → left" stood in a scheme, and the key was on the right."""
    assert doubtful("Insert 60: 60 < 54 → left; 60 > 48 → right.") == ["60 < 54 (it is not)"]
    assert doubtful("Here $7.5 > 9$, so stop.") == ["7.5 > 9 (it is not)"]
    for fine in (
        "60 > 54 → right", "94 < 88? No.", "if 5 > 7 then", "9 < 4 is false", "| 49 < 40 | no |",
        "900 mA < 1 A", "5 > 1 kΩ", "2x < 1", "3 + 4 < 5 + 6", "9 < 3 + 8", "x[3] > 2^4",
        "```python\n5 < 3\n```",
    ):
        assert doubtful(fine) == [], fine


def test_a_network_holds_one_link_a_line():
    """The chains of a hash table were drawn as a network of slots and keys."""
    for chain in ("3 -> 14 -> 3", "3 - 14 - 5", "A → B → C"):
        assert "more than one link" in read_network(f"A -> B\n{chain}").problems[0]
    assert not read_network("A - B -5\nB -> C 4").problems
    # A missing child is no node.
    tree = read_network("8 -> null left\n8 -> 10\n10 -> None")
    assert [(e.a, e.b) for e in tree.edges] == [("8", "10")] and not tree.problems


def test_without_a_ground_the_minus_side_of_the_source_is_below():
    """The battery of a divider between a and b was drawn upside down."""
    assert read_circuit("V1 x b 12 V\nR1 x a 4 kΩ\nR2 a b 6 kΩ").reference == "b"
    # Where more parts meet comes first, and a named ground before all.
    assert read_circuit("V1 a b 9 V\nR1 a c 1 Ω\nR2 c b 2 Ω\nR3 c a 3 Ω").reference == "a"
    assert read_circuit("V1 a b 9 V\nR1 a 0 1 Ω\nR2 0 b 2 Ω").reference == "0"


def test_a_tree_may_have_one_key():
    """The tree after the first insertion was printed as text."""
    one = _drawn("network", "86")
    assert (one.problems, one.facts) == ((), "") and read_network("86").nodes == ["86"]
    some = read_network("A - B 4\nC\nS0")
    assert some.nodes == ["A", "B", "C", "S0"] and not some.problems
    assert read_network("directed").problems and read_network("").problems
    assert "minimum" not in _drawn("network", "A - B 4\nC").facts


def test_distances_come_nearest_first():
    """That is the order in which Dijkstra's algorithm takes the nodes, and a
    marking scheme had two of them the wrong way round."""
    facts = _drawn("network", "start: A\nA -> C 12\nB -> D 6\nA -> B 10\nC -> D 5\nE -> A 1").facts
    assert facts == ("Shortest distances from A, nearest first: B = 10 (A-B), C = 12 (A-C), "
                     "D = 16 (A-B-D), E cannot be reached")


def test_lines_are_told_apart_by_name():
    axes = "x: Quantity (units)\ny: Price (USD)\n"
    bare = read_plot(f"{axes}line: (0,40) (200,0)\nline: (0,4) (200,24)")
    assert "not all have a name" in bare.problems[0]
    # A remark behind a line is its name, and its numbers are no points.
    named = read_plot(f"{axes}line: (0,40) (200,0)  // demand (1,2)\nline Supply: (0,4) (200,24)")
    assert not named.problems and [s.label for s in named.series] == ["demand (1,2)", "Supply"]
    assert [len(s.points) for s in named.series] == [2, 2]
    # Measurements and the line through them look different enough.
    assert not read_plot(f"{axes}points: (0,1) (2,5)\nline: (0,1) (2,5)").problems


def test_a_curve_has_no_such_slopes():
    points = " ".join(f"({i},{i * i})" for i in range(9))
    assert _drawn("plot", f"x: t (s)\ny: s (m)\nline: {points}").facts == ""
    assert _drawn("plot", f"x: t (s)\ny: s (m)\ncurve: {points}").facts == ""
    assert read_plot("line: (0,0) (1,1)").problems  # axes without a name


def test_a_network_gives_distances_and_a_spanning_tree():
    facts = _drawn("network", "start: A\nA - B 4\nA - C 2\nB - C 1\nB - D 5").facts
    assert "B 3" in facts or "B = 3" in facts
    assert "D 8" in facts or "D = 8" in facts
    assert "8" in facts.splitlines()[-1]  # A-C, B-C, B-D
    assert read_network("A - A 3\nA - B 1\nB - C 1").problems  # a loop needs a direction
    assert not read_network("S0 -> S0 0\nS0 -> S1 1\nS1 -> S0 1").problems


@pytest.mark.parametrize("body", [
    "50 -> 30\n50 -> 70\n30 -> 20 left",  # a search tree
    "start: S0\nS0 -> S0 0\nS0 -> S1 1\nS1 -> S0 0\nS1 -> S1 1",  # a state diagram
    "100 -> 45 0\n100 -> 55 1\n55 -> 25 0\n55 -> 30 1",  # a Huffman code
    "50 -> 30",  # what is left of a tree
])
def test_trees_and_state_diagrams_have_no_distances(body):
    drawn = _drawn("network", body)
    assert (drawn.problems, drawn.facts) == ((), "")


@pytest.mark.parametrize("told", [
    *prompts.FIGURE_GUIDES.values(), prompts.WRITE_SYSTEM,
])
def test_the_examples_an_examiner_is_shown_can_be_drawn(told):
    shown_to_it = figures(told)
    assert shown_to_it and all(not figure.problems for figure in shown_to_it)


def test_everything_in_a_question_is_worked_out_together():
    text = (
        "```circuit\nV1 a 0 6 V\nR1 a 0 3 Ω\n```\nand\n"
        "```logic\nY = A AND B\n```\n```python\nx = 1\n```"
    )
    assert "2 A" in worked_out(text) and "Truth table" in worked_out(text)
    assert worked_out("no figure here") == ""


# -- sums --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "right",
    [
        "$I = V/R = 12/6 = 2$ A",
        r"$V_2 = 12 \times \frac{2}{1+2} = 8\ \text{V}$",
        "P = 12 V × 1.714 A = 20.6 W",  # rounded on the way
        "$I = 9 / 4.5$ kΩ $= 2$ mA",
        r"$\tau = (50 \times 10^3)(100 \times 10^{-6}) = 5$ s",
        "2.40 / 6 = 0.4 (40%)",  # one number said twice
        "$2 A (5 Ω) = 10 V$",
        r"$v(5) = 12(1 - e^{-1}) = 7.59$ V",
        "x = y + 3",  # not arithmetic
        "speed = 72 km/h = 20 m/s",  # a unit, not a sum
        "TR at $10 = 10 × 200 = $2000, and at $12 it is $1920.",  # money, not formulas
        "```python\nx = 1 + 1 = 3\n```",
    ],
)
def test_sums_that_hold_are_not_questioned(right):
    assert doubtful(right) == []


@pytest.mark.parametrize(
    ("wrong", "value"),
    [("$I = 12 / 4.5 = 2.9$ A", "2.6667"), ("0.45 × 220 = 109", "99"),
     ("TR at $10 = 10 × 200 = $3000", "2000"),
     (r"$\frac{576}{42} = 15.7$ W", "13.714")],
)
def test_sums_that_do_not_come_out_are_named(wrong, value):
    [found] = doubtful(wrong)
    assert value in found
