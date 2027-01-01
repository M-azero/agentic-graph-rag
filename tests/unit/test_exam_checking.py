"""The second examiner (graphrag/exams/checking.py): a question is solved again
without its marking scheme, and where the two differ somebody else finds out who
is right. The model is the stand-in of test_exam_paper, one reply per job."""

from __future__ import annotations

import re

import pytest

from graphrag.core.types import RetrievedChunk
from graphrag.exams.arithmetic import same_but_rounded
from graphrag.exams.checking import SecondExaminer, borne_out, read_comparison, read_ruling
from graphrag.exams.draft import Planned, Written, typed
from graphrag.exams.examiner import Examiner
from tests.unit.test_exam_paper import QUESTION, SAME, SOLUTION, SOLVED, Model

WRONG = SOLUTION.replace("8 V", "4 V")
DIFFER = "<comparison>\n(a) | colleague: 8 V | scheme: 4 V | differ\n</comparison>"
# Nothing the program can work out from the figure.
UNKNOWN = "<comparison>\n(a) | colleague: it rises | scheme: it falls | differ\n</comparison>"


async def _check(question: str = QUESTION, solution: str = SOLUTION, kind: str = "circuit", **said):
    model = Model(**{"solve": SOLVED, "compare": SAME, "rule": "", "correct": "", **said})
    plan = Planned(kind, "Dividers", "easy", 10, "a divider", "dividers")
    draft = Written(plan, question, solution)
    changed = await SecondExaminer(Examiner(model), model).check(draft)
    return draft, model, changed


def _ruling(results: str, right: str = "8 V") -> str:
    """The right result, and which of the two in the request it is."""
    line = next(row for row in results.split("\n") if "first:" in row)
    first = line.split("first:")[1].split("|")[0].strip()
    return f"<ruling>\n(a) | {right} | {'first' if first == right else 'second'}\n</ruling>"


async def test_the_same_results_are_a_check():
    draft, model, changed = await _check()
    assert (draft.checked, changed, draft.solution) == (True, False, SOLUTION)
    assert model.jobs() == ["solve", "compare"]


async def test_a_correction_that_corrects_nothing_is_sent_back():
    """Ruled wrong, returned as it was, still different, and printed: a part that
    had been decided was not looked at again."""
    fault = DIFFER + "<faults>part (a): 4 V is the voltage across the other resistor</faults>"
    draft, model, _ = await _check(
        solution=WRONG, compare=[DIFFER, fault, SAME], rule=_ruling,
        correct=[f"<solution>{WRONG}</solution>", f"<solution>{SOLUTION}</solution>"],
    )
    assert draft.checked and draft.solution == SOLUTION
    assert model.jobs() == ["solve", "compare", "rule", "rule"] + ["correct", "compare"] * 2
    first, second = (user for job, user in model.asked if job == "correct")
    assert "(a): right is 8 V" in first and "(a): right is 8 V" in second
    assert "across the other resistor" in second
    # One that never comes right is not called checked.
    draft, _, _ = await _check(
        solution=WRONG, compare=DIFFER, rule=_ruling, correct=f"<solution>{WRONG}</solution>",
    )
    assert not draft.checked and draft.unfinished


async def test_the_corrector_writes_out_the_colleagues_working():
    """Told the right result only, a model that thinks solved it all again and ran
    out of room, and one that does not left the wrong steps as they were."""
    thinker = Model(solve=SOLVED.replace("8</w", "V_b = 12 · 20/30</w"),
                    compare=[DIFFER, SAME], rule=_ruling, correct="")
    writer = Model(correct=f"<solution>{SOLUTION}</solution>")
    draft = Written(Planned("circuit", "t", "easy", 10, "", ""), QUESTION, WRONG)
    await SecondExaminer(Examiner(writer), thinker).check(draft)
    assert draft.checked and draft.solution == SOLUTION
    assert writer.jobs() == ["correct"] and "correct" not in thinker.jobs()
    told = writer.told("correct")
    assert "parts named above" in told and "V_b = 12 · 20/30" in told
    # Nothing is said about it where no result is wrong.
    _, model, _ = await _check(
        compare=[SAME.replace("none", "(b): say why."), SAME],
        correct=f"<solution>{SOLUTION}</solution>",
    )
    assert "say why" in model.told("correct") and "<working>" not in model.told("correct")
    # A reply of no use, and the other model is asked after all.
    thinker = Model(solve=SOLVED, compare=[DIFFER, SAME], rule=_ruling,
                    correct=f"<solution>{SOLUTION}</solution>")
    draft = Written(Planned("circuit", "t", "easy", 10, "", ""), QUESTION, WRONG)
    await SecondExaminer(Examiner(Model(correct="Done.")), thinker).check(draft)
    assert draft.checked and "correct" in thinker.jobs()


async def test_a_fault_in_what_was_corrected_is_heard():
    """The results were put right and two rows of the table stood the wrong way
    round. It was said, and not listened to: that part had been decided."""
    rows = "<faults>(a): the 4 Ω row comes before the 8 Ω row. Swap them.</faults>"
    draft, model, _ = await _check(
        solution=WRONG, compare=[DIFFER, SAME[:SAME.index("<faults>")] + rows, SAME], rule=_ruling,
        correct=[f"<solution>{SOLUTION}</solution>", f"<solution>{SOLUTION} Swapped.</solution>"],
    )
    assert draft.checked and draft.solution.endswith("Swapped.")
    assert model.jobs().count("rule") == 2
    # A part where the scheme had been right all along stays decided.
    slip = "<comparison>(a) | colleague: 5 V | scheme: 8 V | differ</comparison>"
    draft, model, _ = await _check(
        compare=[slip + "<faults>(b): add the unit.</faults>",
                 slip + "<faults>(a): it should be 5 V.</faults>", SAME],
        rule=_ruling, correct=f"<solution>{SOLUTION} In V.</solution>",
    )
    assert draft.checked and model.jobs().count("correct") == 1


async def test_nobody_thinks_when_the_tokens_are_used():
    """Thinking is where they go, and now and then it brings nothing."""

    class Meter:
        totals = (900, 200)

    thinker, writer = Model(), Model(solve=SOLVED, compare=SAME)
    desk = Examiner(writer, meter=Meter())
    desk.allowance = 1000
    draft = Written(Planned("circuit", "t", "easy", 10, "", ""), QUESTION, SOLUTION)
    await SecondExaminer(desk, thinker).check(draft)
    assert draft.checked and not thinker.asked and writer.jobs() == ["solve", "compare"]


async def test_right_is_first_tells_the_corrector_nothing():
    def whose(results: str) -> str:
        return re.sub(r"\| 8 V \| (\w+)", r"| \1 | \1", _ruling(results))

    _, model, _ = await _check(
        solution=WRONG, compare=[DIFFER, SAME], rule=whose,
        correct=f"<solution>{SOLUTION}</solution>",
    )
    assert "(a): right is 8 V. The marking scheme has 4 V." in model.told("correct")
    assert read_ruling("<ruling>(b) | first: 24 V | first</ruling>") == {"b": ("24 V", "first")}


async def test_whoever_solves_it_again_does_not_see_the_solution():
    """Shown the mistake, a model signs it off (this one did, every time)."""
    _, model, _ = await _check()
    assert "Voltage divider" not in model.told("solve")
    assert "(a) 8 V" in model.told("compare") and "Voltage divider" in model.told("compare")
    # Both are given what the program worked out from the figure.
    for job in ("solve", "compare"):
        assert "<computed>" in model.told(job) and "b = 8 V" in model.told(job)


async def test_a_wrong_result_is_found_and_put_right():
    draft, model, changed = await _check(
        solution=WRONG, compare=[DIFFER, SAME], rule=_ruling,
        correct=f"<solution>{SOLUTION}</solution>",
    )
    assert draft.checked and changed and draft.solution == SOLUTION
    # Compared again once it was put right.
    assert model.jobs() == ["solve", "compare", "rule", "rule", "correct", "compare"]
    assert "(a): right is 8 V. The marking scheme has 4 V." in model.told("correct")
    # Whoever decides is not told whose result is whose, nor shown the scheme, and
    # is asked twice with the two the other way round.
    one, other = (user for job, user in model.asked if job == "rule")
    assert "(a) | first: 8 V | second: 4 V" in one
    assert "(a) | first: 4 V | second: 8 V" in other
    assert not re.search("scheme|colleague|Voltage divider", one)


async def test_a_slip_of_the_colleague_changes_nothing():
    draft, model, changed = await _check(
        compare="<comparison>(a) | colleague: 5 V | scheme: 8 V | differ</comparison>",
        rule=_ruling,
    )
    assert draft.checked and not changed and not draft.disputed
    assert model.jobs() == ["solve", "compare", "rule", "rule"]


async def test_whoever_decides_knows_what_the_course_teaches():
    """A lecture puts the cost of a search at 1 + α, another book at α. Without
    the lecture in front of it, a model "corrected" the scheme to the book."""
    model = Model(solve=SOLVED, compare=DIFFER, rule=_ruling, correct="")
    passage = RetrievedChunk("c1", "Voltages are measured from node b.", "up/a1_Lecture 1.pdf", 1.0)
    draft = Written(Planned("circuit", "t", "easy", 10, "", ""), QUESTION, WRONG,
                    passages=[passage])
    await SecondExaminer(Examiner(model), model).check(draft)
    assert "measured from node b" in model.told("rule")
    assert "measured from node b" not in model.told("solve") + model.told("compare")


async def test_the_values_of_the_figure_have_the_last_word():
    """Both rulings were for 10 V, with "open-circuit voltage 20 V" above them,
    worked out by the program."""
    draft, model, changed = await _check(
        compare=DIFFER.replace("4 V", "5 V"), rule=lambda asked: _ruling(asked, "5 V"),
    )
    assert draft.disputed and not draft.checked and not changed
    assert "8 V (first) is one of the computed values" in model.told("rule")
    assert "5 V (second) is not one of the computed values" in model.told("rule")
    # 4 V is one too (it stands across R1), so here the figure does not decide.
    draft, model, _ = await _check(compare=DIFFER, rule=lambda asked: _ruling(asked, "4 V"))
    assert draft.checked and "4 V (second) is one of the computed values" in model.told("rule")


def test_which_result_the_computed_values_bear_out():
    facts = "open-circuit voltage 20 V, equivalent resistance 10 Ω; the most power is 10 W"
    assert borne_out("V = 20 V, R = 10 Ω", "V = 10 V, R = 10 Ω", facts) == "colleague"
    assert borne_out("2.5 W", "0.01 kW", facts) == "scheme"
    assert borne_out("3 A", "2 A", facts) == ""  # no current was worked out
    assert borne_out("10 W", "10 W delivered", facts) == ""  # not a matter of numbers
    assert borne_out("7 V", "9 V", facts) == ""  # both are wrong, or about something else
    assert borne_out("20 V", "$20 \\times 5/10$", facts) == ""


async def test_two_rulings_that_differ_settle_nothing():
    first = "<ruling>(a) | | first</ruling>"  # the colleague's, then the scheme's
    draft, _, _ = await _check(compare=UNKNOWN, rule=first)
    assert draft.disputed and not draft.checked
    # "The scheme's" and "both" both leave the scheme as it is.
    draft, _, changed = await _check(compare=UNKNOWN, rule=[
        "<ruling>(a) | | second</ruling>", "<ruling>(a) | | both</ruling>",
    ])
    assert draft.checked and not changed


async def test_a_difference_cannot_be_explained_away():
    """"colleague: 24 V, scheme: 20 V, scheme right" was printed once."""
    draft, model, _ = await _check(
        solution=WRONG, rule=_ruling, correct=f"<solution>{SOLUTION}</solution>",
        compare=[DIFFER.replace("differ", "same"), SAME],
    )
    assert "rule" in model.jobs() and draft.solution == SOLUTION


async def test_three_results_are_a_dispute():
    draft, model, changed = await _check(
        solution=WRONG, compare=DIFFER, rule="<ruling>(a) | 6 V | neither</ruling>",
    )
    assert draft.disputed and not draft.checked and not changed
    assert model.jobs() == ["solve", "compare", "rule", "rule"]


@pytest.mark.parametrize("ruling", [
    "<ruling>(a) | 8 V | {scheme}</ruling>",  # names one result, and the other one's side
    "<ruling>(a) | {colleague}</ruling>",  # only the side
])
async def test_the_number_counts_and_not_the_name(ruling):
    def rule(asked: str) -> str:
        colleague, ours = ("first", "second") if "first: 8 V" in asked else ("second", "first")
        return ruling.format(colleague=colleague, scheme=ours)

    draft, model, _ = await _check(
        solution=WRONG, compare=[DIFFER, SAME], rule=rule,
        correct=f"<solution>{SOLUTION}</solution>",
    )
    assert draft.checked and "right is 8 V" in model.told("correct")


async def test_a_question_that_can_be_read_in_two_ways_is_changed():
    clearer = QUESTION.replace("Calculate the voltage", "Calculate the no-load voltage")
    draft, model, _ = await _check(
        compare=[DIFFER, SAME], rule="<ruling>(a) | with or without a load? | unclear</ruling>",
        correct=f"<question>{clearer}</question><solution>{SOLUTION}</solution>",
    )
    assert draft.checked and not draft.disputed and "no-load" in draft.question
    assert model.jobs() == ["solve", "compare", "rule", "rule", "correct", "solve", "compare"]
    assert "(a): with or without a load?" in model.told("correct")
    # Left as it was, it is no clearer: another question has to take its place.
    draft, _, _ = await _check(
        compare=DIFFER, rule="<ruling>(a) | with or without a load? | unclear</ruling>",
        correct=f"<solution>{SOLUTION}</solution>",
    )
    assert draft.disputed and not draft.checked


async def test_faults_in_a_part_in_dispute_are_left_to_the_ruling():
    """Whoever noticed the difference also said the scheme was wrong. It was not."""
    faults = (
        "<faults>Part (a) of the scheme is wrong: it should be 5 V.\n"
        "(b): the unit is missing. Add V.</faults>"
    )
    draft, model, _ = await _check(
        compare=["<comparison>(a) | colleague: 5 V | scheme: 8 V | differ</comparison>" + faults,
                 SAME],
        rule=_ruling, correct=f"<solution>{SOLUTION} In V.</solution>",
    )
    assert draft.checked and model.jobs().count("rule") == 2
    assert "Add V." in model.told("correct") and "5 V" not in model.told("correct")


async def test_another_fault_in_a_part_in_dispute_is_heard():
    """The sketch had a wrong point, and was printed: its part was in dispute
    only because whoever solved it again had drawn nothing."""
    draft, model, _ = await _check(
        compare=["<comparison>(a) | colleague: 8 V, no sketch | scheme: 8 V and a sketch | differ"
                 "</comparison><faults>(a): the line ends at (200,28), and it is (200,24).\n"
                 "(a): 8 V needs a sketch.</faults>", SAME],
        rule="<ruling>(a) | 8 V | both</ruling>", correct=f"<solution>{SOLUTION} So.</solution>",
    )
    assert draft.checked and draft.solution.endswith("So.")
    assert "(200,24)" in model.told("correct") and "needs a sketch" not in model.told("correct")


async def test_the_last_look_is_at_the_results_only():
    """Whoever is asked for faults finds one every time."""
    draft, model, _ = await _check(
        compare=SAME.replace("none", "(b): say why."), correct=f"<solution>{SOLUTION}</solution>",
    )
    assert draft.checked
    assert model.jobs() == ["solve", *["compare", "correct"] * 2, "compare"]


async def test_a_question_that_was_put_right_three_times_is_still_compared():
    """It went out as "not checked", though nothing was wrong with it any more."""
    versions = [QUESTION.replace("feeds", word) for word in ("drives", "supplies", "powers")]
    draft, model, _ = await _check(
        solve=[*(SOLVED.replace("none", f"Value {i} is missing.") for i in range(3)), SOLVED],
        correct=[f"<question>{q}</question><solution>{SOLUTION}</solution>" for q in versions],
    )
    assert draft.checked and "powers" in draft.question
    assert model.jobs() == [*["solve", "correct"] * 3, "solve", "compare"]


async def _ticked(results: str, fault: str = "none") -> Written:
    question = "Which link closes a cycle?\nA) P-Q\nB) Q-R\nC) R-S\nD) S-T"
    draft, _, _ = await _check(
        question, "B. It does.", "mcq",
        solve=f"<results>\n{results}\n</results><fault>{fault}</fault>",
    )
    return draft


async def test_every_option_is_judged():
    """Two links closed a cycle. Whoever solved it stopped at the first one, and
    the solution said of the other that it "is added later"."""
    each = "A) wrong: joins two groups\nB) right: closes P-Q-R\nC) wrong: new node\nD) {}: so"
    assert (await _ticked(each.format("wrong"))).checked
    draft = await _ticked(each.format("right"))
    assert not draft.checked and "the solution says B, and who solved it B and D" in draft.disputed
    # A letter alone is an answer too, and so is none.
    assert (await _ticked("B")).checked and (await _ticked("**B)** correct")).checked
    assert "who solved it C" in (await _ticked("C")).disputed
    none = await _ticked(each.replace("right", "wrong").format("wrong"))
    assert "none of them" in none.disputed
    assert "a link is missing" in (await _ticked("B", fault="a link is missing")).disputed


async def test_a_correction_does_not_lose_the_figure():
    """"In the circuit below", and there was none any more."""
    words = QUESTION[:QUESTION.index("```")] + "See the circuit below.\n\n(a) Find it. [10]"
    draft, _, changed = await _check(
        solve=SOLVED.replace("none", "The source has no sign."),
        correct=f"<question>{words}</question><solution>{SOLUTION}</solution>",
    )
    assert draft.question == QUESTION and not changed and not draft.checked and draft.unfinished


async def test_an_examiner_who_thinks_too_long_is_replaced():
    """All of the budget went on thinking: the reply is empty. The model that
    writes the questions does not think first, so it is asked instead."""
    lost = {"solve": "", "compare": SAME}
    thinker, writer = Model(**lost), Model(solve=SOLVED)
    draft = Written(Planned("circuit", "t", "easy", 10, "", ""), QUESTION, SOLUTION)
    await SecondExaminer(Examiner(writer), thinker).check(draft)
    assert draft.checked
    assert thinker.jobs() == ["solve", "compare"] and writer.jobs() == ["solve"]


async def test_marks_are_no_matter_for_an_examiner():
    unmarked = SOLUTION.replace("$ [3] = **8 V** [3]", "$ [1] = **8 V** [1]")
    draft, model, changed = await _check(solution=unmarked)
    assert draft.checked and not changed and model.jobs() == ["solve", "compare"]
    # What the question is worth is what its parts add up to, not what was planned.
    assert "worth 10 marks" in model.told("solve")
    _, model, _ = await _check(QUESTION.replace("[6]", "[9]"))
    assert "worth 13 marks" in model.told("solve")


async def test_a_changed_question_is_solved_again():
    changed = QUESTION.replace("12 V source feeds", "12 V battery feeds")
    draft, model, _ = await _check(
        compare=[SAME.replace("none", "The source is a battery in the figure."), SAME],
        correct=f"<question>{changed}</question><solution>{SOLUTION}</solution>",
    )
    assert draft.checked and "battery feeds" in draft.question
    assert model.jobs() == ["solve", "compare", "correct", "solve", "compare"]


async def test_a_question_at_fault_is_put_right_before_anything_is_compared():
    """Whoever solves it and finds two things that contradict each other is
    nearly always right, and compared as it stood the scheme was "corrected"."""
    fault = "The text says 12 V and the figure 9 V."
    mended = QUESTION.replace("feeds two", "feeds these two")
    draft, model, changed = await _check(
        solve=[SOLVED.replace("none", fault), SOLVED],
        correct=f"<question>{mended}</question><solution>{SOLUTION}</solution>",
    )
    assert draft.checked and changed and "these two" in draft.question
    assert model.jobs() == ["solve", "correct", "solve", "compare"]
    assert fault in model.told("correct")
    # A fault that is none is heard once. The question stays, and is compared.
    draft, model, _ = await _check(
        solve=SOLVED.replace("none", fault), correct=f"<solution>{SOLUTION}</solution>",
    )
    assert draft.checked and model.jobs() == ["solve", "correct", "compare"]


async def test_a_figure_in_the_marking_scheme_can_be_drawn():
    broken = SOLUTION + "\n\n```plot\nx: t (s)\ny: v (V)\ncurve: rising\n```"
    draft, model, _ = await _check(solution=broken, correct=f"<solution>{SOLUTION}</solution>")
    assert draft.checked and "```plot" not in draft.solution
    assert model.jobs() == ["solve", "compare", "correct", "compare"]
    assert "A figure in the marking scheme cannot be drawn" in model.told("correct")


async def test_a_broken_figure_is_mended_before_it_is_solved():
    draft, model, _ = await _check(
        QUESTION.replace("R1 a b 1 kΩ", "R1 a a 1 kΩ"),
        correct=f"<question>{QUESTION}</question><solution>{SOLUTION}</solution>",
    )
    assert draft.checked and "R1 a b 1 kΩ" in draft.question
    assert model.jobs() == ["correct", "solve", "compare"]
    assert "cannot be drawn" in model.told("correct")


async def test_what_nobody_could_check_is_not_called_checked():
    down = RuntimeError("down")
    for job in ("solve", "compare", "rule", "correct"):
        draft, _, _ = await _check(**{
            "solution": WRONG, "compare": DIFFER, "rule": _ruling, job: down,
        })
        assert not draft.checked and not draft.disputed
        assert not draft.unfinished  # nobody could be asked: not the question's fault
    draft, model, _ = await _check(compare="(a) is right, and so is (b), because ...")
    assert not draft.checked and model.jobs() == ["solve", "compare", "compare"]  # asked twice
    # A correction that lost most of the scheme is a comment on it.
    draft, _, changed = await _check(
        solution=WRONG, compare=DIFFER, rule=_ruling, correct="<solution>It is 8 V.</solution>",
    )
    assert not draft.checked and not changed and draft.solution == WRONG


async def test_formulas_typed_as_text_are_set_as_maths():
    typed_out = SOLUTION + " $v$ falls as e⁻ᵗ/τ."
    draft, model, _ = await _check(
        solution=typed_out, correct=f"<solution>{SOLUTION} As $e^{{-t/\\tau}}$.</solution>",
    )
    assert draft.checked and "⁻" not in draft.solution
    assert "outside dollar signs" in model.told("correct")
    for wrong in ("10 – 5 e⁻²/τ", "aⁿ/b", "v = 5 e^{-t/τ}", "is \\frac{1}{2} V", "$x$ and R_{2}"):
        assert typed(wrong)
    for fine in ("6 × 10⁻³ W", "9.81 m/s²", "x²/2", "2ⁿ − 1", "m s⁻¹", "```text\ne⁻ᵗ/τ\n```",
                 "$e^{-t}$ and\n$$\n\\frac{1}{2}\n$$", "`a_{i}`", "30 USD", "x^2"):
        assert not typed(fine)
    # If nobody gets it right, the results are still the ones that were checked.
    for left in ("", f"<solution>{typed_out}</solution>"):
        draft, model, _ = await _check(solution=typed_out, correct=left)
        assert draft.checked and draft.solution == typed_out


async def test_every_part_in_dispute_is_named():
    """Whoever writes the question again has to know."""
    draft, _, _ = await _check(
        compare="<comparison>\n(a) | colleague: 1045 | scheme: 1099 | differ\n"
                "(b) | colleague: it rises | scheme: it falls | differ\n</comparison>",
        rule="<ruling>\n(a) | 900 | neither\n(b) | what is counted | unclear\n</ruling>",
    )
    assert draft.disputed == "- (a): 1045, or 1099\n- (b): what is counted"
    assert not draft.checked


def test_rounding_is_no_difference():
    assert same_but_rounded("10 – 5e^{-t/1.5ms} V", "10 – 5e^{-t/1.485ms} V")
    assert same_but_rounded("i(0) = 3.33 mA", "i(0)=3.37 mA")  # read off a graph
    for other in ("x^3", "-x^2", "x^2 V"):
        assert not same_but_rounded("x^2", other)


def test_comparisons_are_read_as_they_are_written():
    read = read_comparison("""<comparison>
**(a)** | colleague: $|V| = 5$ V | scheme: 5 V | same
(b) | colleague: 72/11 V | scheme: 6.55 V | same (rounded)
(c) | colleague: 2 A | scheme: 3 A | not the same
(c) | colleague: 1 W | scheme: 9 W | differ
(d) | colleague: 2 mA | scheme: 0.002 A | same
(e) | colleague: 50% | scheme: 41.7% | same
(f) | colleague: 220.6 μF, 4∠0° A | scheme: 220.5 μF, 4∠0° A | differ
(g) | colleague: 24 W delivered | scheme: 24 W absorbed | differ
</comparison>
<faults>None.</faults>""")
    assert read.differ == {
        "(c)": ("2 A; 1 W", "3 A; 9 W"), "(e)": ("50%", "41.7%"),
        "(g)": ("24 W delivered", "24 W absorbed"),
    }
    assert read.faults == ""
    assert read_comparison("<comparison>all parts agree</comparison>") is None
    assert read_comparison("") is None


def test_rulings_are_read_by_part():
    ruled = read_ruling(
        "<ruling>\nPart (a) | 24 V | **first**\n(b) | |I| = 2 A | neither.\n</ruling>"
    )
    assert ruled == {"a": ("24 V", "first"), "b": ("|I| = 2 A", "neither")}
