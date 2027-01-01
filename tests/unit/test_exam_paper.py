"""A new exam paper: planned, written, solved a second time, printed
(graphrag/exams/paper.py). The model is a stand-in with one reply per job."""

from __future__ import annotations

import asyncio
import json
import random
import re
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage

from graphrag.agent.live import LiveChannel, use_channel
from graphrag.core.types import RetrievedChunk
from graphrag.exams import prompts
from graphrag.exams.draft import asked, faults, missing, settle_marks, slips, tidy, untidy
from graphrag.exams.layout import is_practice, questions
from graphrag.exams.paper import (
    NotTaught,
    PaperBuilder,
    Shape,
    papers_for,
    read_plan,
    shape_of,
    share_marks,
)
from graphrag.exams.request import CLASSICAL, MCQ, MIXED, MOCK, PAST, SOLVE, PaperRequest

CIRCUIT = "```circuit\nV1 a 0 12 V\nR1 a b 1 kΩ\nR2 b 0 2 kΩ\n```"
QUESTION = f"""A 12 V source feeds two resistors.

{CIRCUIT}

(a) Calculate the voltage at node b. [6]

(b) Justify what a third resistor changes. [4]"""
SOLUTION = """**(a)** Voltage divider [source: S1]: $V_b = 12 \\times 2/3$ [3] = **8 V** [3]

**(b)** The lower resistance falls [source: S9], and so does the voltage. [4]"""
SAME = (
    "<comparison>\n(a) | colleague: 8 V | scheme: 8 V | same\n(b) | colleague: it falls | "
    "scheme: it falls | same\n</comparison>\n<faults>none</faults>"
)
SOLVED = "<working>8</working><results>(a) 8 V</results><fault>none</fault>"


def _question(question: str = QUESTION, solution: str = SOLUTION) -> str:
    return f"<question>\n{question}\n</question>\n<solution>\n{solution}\n</solution>"


def _plan(*kinds: str, **more) -> str:
    return json.dumps({
        "covered": True, "title": "Circuits: mock exam", "language": "English",
        "instructions": "Answer everything.",
        "sections": [{"title": "", "questions": [
            {"kind": kind, "topic": f"Topic {i}", "level": "easy", "marks": 10,
             "asks": f"situation {i} with data", "search": f"words {i}"}
            for i, kind in enumerate(kinds, 1)
        ]}],
        **more,
    })


class Model:
    """Replies by job. A list is used up one by one, its last reply kept."""

    def __init__(self, **replies):
        self.replies = {k: list(v) if isinstance(v, list) else [v] for k, v in replies.items()}
        self.asked: list[tuple[str, str]] = []

    async def ainvoke(self, messages, config=None):
        system, user = messages[0][1], messages[1][1]
        job = next(name for name, text in (
            ("plan", prompts.PLAN_SYSTEM), ("write", prompts.WRITE_SYSTEM),
            ("write", prompts.WRITE_SHORT_SYSTEM),
            ("solve", prompts.SOLVE_SYSTEM), ("compare", prompts.COMPARE_SYSTEM),
            ("rule", prompts.RULE_SYSTEM), ("correct", prompts.CORRECT_SYSTEM),
        ) if text == system)
        self.asked.append((job, user))
        await asyncio.sleep(0)
        waiting = self.replies[job]
        reply = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        reply = reply(user) if callable(reply) else reply
        if isinstance(reply, Exception):
            raise reply
        return AIMessage(reply)

    def jobs(self) -> list[str]:
        return [job for job, _ in self.asked]

    def work(self) -> list[str]:
        """The jobs after the plan."""
        return [job for job in self.jobs() if job != "plan"]

    def told(self, job: str) -> str:
        """What was asked the first time this job was done."""
        return next(user for name, user in self.asked if name == job)


async def _search(query: str, k: int) -> list[RetrievedChunk]:
    return [RetrievedChunk(f"c{i}", f"passage {i} about dividers", f"up/abcdef0{i}_Lecture {i}.pdf",
                           0.9) for i in range(1, 3)]


def _build(model, request=None, **more):
    request = request or PaperRequest(SOLVE, "dividers", count=1)
    return PaperBuilder(
        request, llm=model, search=more.pop("search", _search), rng=random.Random(1), **more
    ).build()


def _model(**more) -> Model:
    return Model(**{"plan": _plan("circuit"), "write": _question(), "solve": SOLVED,
                    "compare": SAME, "correct": "", **more})


# -- the whole way ---------------------------------------------------------------------


async def test_a_question_is_planned_written_solved_again_and_compared():
    model = _model()
    done = await _build(model)
    assert model.jobs() == ["plan", "write", "solve", "compare"]
    [question] = questions(done.answer)
    assert (question.kind, question.marks) == ("Circuit", 10)
    assert question.topic == "Topic 1"
    assert CIRCUIT in question.question
    # Short tags became real names; one that stands for nothing is gone.
    assert "[source: up/abcdef01_Lecture 1.pdf]" in question.solution
    assert "S9" not in done.answer and "S1]" not in done.answer
    assert [c.source for c in done.sources] == ["up/abcdef01_Lecture 1.pdf"]
    assert "worked out a second time" in done.answer


async def test_a_question_with_three_results_is_written_again():
    """Nobody agrees on it, so it is not clear enough to print."""
    model = _model(
        write=[_question(solution=SOLUTION.replace("8 V", "4 V")), _question()],
        compare=["<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>", SAME],
        rule="<ruling>(a) | 6 V | neither</ruling>",
    )
    done = await _build(model)
    checked = ["write", "solve", "compare"]
    assert model.jobs() == ["plan", *checked, "rule", "rule", *checked]
    assert "**8 V**" in done.answer and "worked out a second time" in done.answer
    # Whoever writes it again is told what could not be settled, and only then.
    first, again = (user for job, user in model.asked if job == "write")
    assert "- (a): 8 V, or 4 V" in again and "asked again" not in first
    # Twice in dispute: it is printed, and the reader is told.
    done = await _build(_model(
        compare="<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>",
        rule="<ruling>(a) | 6 V | neither</ruling>",
    ))
    assert is_practice(done.answer) and "Two examiners got different results for Q1" in done.answer
    [question] = questions(done.answer)
    assert "**Not settled:**" in question.solution and question.topic == "Topic 1"


async def test_after_two_disputes_something_else_is_asked():
    """Written again, a question that cannot be settled often is the same one."""
    differ = "<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>"
    model = _model(compare=[differ, differ, SAME], rule="<ruling>(a) | 6 V | neither</ruling>")
    done = await _build(model)
    assert "worked out a second time" in done.answer and "Not settled" not in done.answer
    first, second, third = (
        user.split("What it is: ")[1] for job, user in model.asked if job == "write"
    )
    assert first.startswith("situation 1 with data") and second.startswith("situation 1 with data")
    assert third.startswith("A concrete situation with data in which")


async def test_a_question_nobody_could_check_says_so():
    done = await _build(_model(solve=RuntimeError("down")))
    assert "not checked a second time" in done.answer
    assert is_practice(done.answer)


async def test_a_marking_scheme_that_thinks_aloud_is_never_printed():
    aloud = SOLUTION + "\n\nWait, error: let me recalculate. It is 6 V. Actually 8 V."
    assert untidy(aloud) and not untidy(SOLUTION)
    # The second examiner is told, and gives a clean one.
    model = _model(
        write=_question(solution=aloud), correct=f"<solution>{SOLUTION}</solution>",
    )
    done = await _build(model)
    assert "Wait" not in done.answer
    assert "not fit to print" in model.told("correct")
    # If it stays, another question is written in its place.
    model = _model(write=[_question(solution=aloud), _question()])
    done = await _build(model)
    assert "Wait" not in done.answer and len(questions(done.answer)) == 1


@pytest.mark.parametrize("text", [
    "The processes wait, then P2 runs.", "An HMM has hidden states.",
    "The laws hold on average.", "Recalculate the current with the new load.",
    "Customers wait: the queue is full.", "The value is actually measured.",
    "Assume the source is ideal.", "Let the current be $I$.",
    "Is $8/3$ whole? No, so it is rounded up.", "(b) Does the load get $12/2$? No: 4 V.",
    "Compare 7 - 2 with 9? No, skip it.", "5 + 1 > 9? No, go left.", "Go on. 7 < 5? No.",
])
def test_ordinary_sentences_are_not_thinking_aloud(text):
    assert not untidy(text)


@pytest.mark.parametrize("text", [
    "B is wrong? Wait: check the elasticity.", "So \"falls\" is actually correct.",
    "I will assume the supply was meant to be Qs = P.", "D. 25: a slip in the tax or other error.",
    "Actually, with no load it is 24 V.", "I misread the options.",
    "KCL at B: the current through the source is $v_B/0$? No: it follows from KCL.",
    "A) 1000: 0.5*20*100? No, that is the area.",
])
def test_thinking_aloud_has_many_ways(text):
    assert untidy(text)


async def test_a_graph_to_sketch_is_in_the_solution():
    plot = "```plot\nx: t (s)\ny: v (V)\ncurve: (0,0) (1,6) (2,8)\n```"
    sketched = _question(QUESTION.replace(CIRCUIT, "The switch closes."), f"{SOLUTION}\n\n{plot}")
    done = await _build(_model(plan=_plan("graph"), write=sketched))
    [question] = questions(done.answer)
    assert question.kind == "Graph" and "```plot" in question.solution


async def test_a_tree_to_draw_is_in_the_solution():
    """A question that shows it would give the answer away."""
    tree = "```network\n50 -> 30\n50 -> 70\n```"
    drawn = _question(QUESTION.replace(CIRCUIT, "Insert 50, 30, 70."), f"{SOLUTION}\n\n{tree}")
    model = _model(plan=_plan("network"), write=drawn)
    [question] = questions((await _build(model)).answer)
    assert question.kind == "Network" and tree in question.solution
    assert model.jobs().count("write") == 1


@pytest.mark.parametrize("written, printed", [
    ("(source S1)", "[source: up/abcdef01_Lecture 1.pdf]"),
    ("[source S1]", "[source: up/abcdef01_Lecture 1.pdf]"),
    ("(KVL, source: S1)", "(KVL) [source: up/abcdef01_Lecture 1.pdf]"),
    ("[source: S1, S2]",
     "[source: up/abcdef01_Lecture 1.pdf] [source: up/abcdef02_Lecture 2.pdf]"),
])
async def test_a_source_is_cited_however_it_was_written(written, printed):
    done = await _build(_model(write=_question(solution=SOLUTION.replace("[source: S1]", written))))
    assert f"Voltage divider {printed}: $V_b" in done.answer


def test_what_a_question_speaks_of_is_there():
    table = "| R (Ω) | I (A) |\n|---|---|\n| 2 | ? |"
    for bare in ("Find the current in the circuit shown.", "Complete the table below.",
                 "Sketch it on the axes below."):
        assert "and there is none" in missing("problem", bare, "")
    assert not missing("problem", f"Find the current in the circuit shown.\n\n{CIRCUIT}", "")
    assert not missing("problem", f"Complete the table below.\n\n{table}", "")
    # It has its table, and no circuit.
    assert 'it says "circuit is shown"' in missing("table", f"The circuit is shown.\n\n{table}", "")


async def test_a_question_without_its_figure_is_asked_for_again():
    bare = QUESTION.replace(CIRCUIT, "")
    model = _model(write=[_question(bare), _question()])
    done = await _build(model)
    assert "```circuit" in done.answer
    assert "does not show the whole circuit" in model.asked[2][1]
    # Never with one, and it is a word problem under its own name.
    model = _model(write=_question(bare))
    assert questions((await _build(model)).answer)[0].kind == "Problem"
    # Twice is enough: the last try is not about a circuit any more.
    last = [user for job, user in model.asked if job == "write"][2]
    assert "Kind: Problem" in last and "the student has to use Topic 1, in three parts" in last


async def test_a_table_that_speaks_of_a_circuit_stays_a_table():
    table = "| R (Ω) | I (A) |\n|---|---|\n| 2 | ? |"
    spoken = _question(QUESTION.replace(CIRCUIT, f"The circuit is shown.\n\n{table}"))
    differ = "<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>"
    done = await _build(_model(
        plan=_plan("table"), write=[_question(QUESTION.replace(CIRCUIT, table)), spoken],
        compare=[differ, SAME], rule="<ruling>(a) | 6 V | neither</ruling>",
    ))
    assert questions(done.answer)[0].kind == "Table"


async def test_a_reply_without_its_last_tag_is_complete():
    model = _model(write=_question().removesuffix("\n</solution>"))
    assert len(questions((await _build(model)).answer)) == 1
    assert model.jobs().count("write") == 1
    # One that ran on until it was cut off is not.
    model = _model(write=[_question(solution="x = 1\n" * 2000).removesuffix("\n</solution>"),
                          _question()], correct="")
    assert "x = 1" not in (await _build(model)).answer


# -- ticked questions ------------------------------------------------------------------


def _mcq(user: str) -> str:
    """The question that the plan asks for under "Topic 3"."""
    i = int(user.split("Topic: Topic ")[1].split("\n")[0])
    return _question(f"What is {i} times two?\nA) {i}\nB) {2 * i}\nC) {3 * i}\nD) 0",
                     f"B. It is {2 * i} [source: S1].")


def _ticked(n: int, **more) -> Model:
    return _model(**{"plan": _plan(*["mcq"] * n), "write": _mcq,
                     "solve": "<results>B</results><fault>none</fault>", **more})


TICKED = PaperRequest(MOCK, style=MCQ, count=4)


async def test_each_ticked_question_is_written_alone_and_checked_by_its_letter():
    model = _ticked(4)
    done = await _build(model, TICKED)
    # Nothing is left to compare.
    assert sorted(model.jobs()) == ["plan", *["solve"] * 4, *["write"] * 4]
    assert [q.solution[0] for q in questions(done.answer)] == ["B"] * 4
    assert "A) 3  \nB) 6  \n" in done.answer  # each option on its own line
    assert "a second time before" in done.answer


async def test_the_right_option_stands_where_the_paper_wants_it():
    """Left to itself a model puts it second nearly every time."""
    model = _ticked(20)
    await _build(model, PaperRequest(MOCK, style=MCQ, count=20))
    told = "".join(user for job, user in model.asked if job == "write")
    assert all(told.count(f"The right option is {letter}.") > 1 for letter in "ABCD")


async def test_half_of_the_statements_are_true():
    """And the writer decides which, not the plan."""
    model = _model(plan=_plan(*["truefalse"] * 12), write=_question("It is so.\nA) True\nB) False",
                   "A. It is."), solve="<results>A</results><fault>none</fault>")
    await _build(model, PaperRequest(MOCK, style=MIXED, count=12))
    told = "".join(user for job, user in model.asked if job == "write")
    assert told.count("Write a statement that is true, also where the plan gives another.") > 2
    assert told.count("Write a statement that is false, also where the plan gives another.") > 2


async def test_a_ticked_solution_carries_no_marks():
    """It is right or wrong as a whole. A bare [1] may be what a program prints."""
    done = await _build(_model(
        plan=_plan("truefalse"), solve="<results>A</results><fault>none</fault>",
        write=_question("It prints [1].\nA) True\nB) False", "A. It prints [1]. [1 mark]"),
    ), PaperRequest(MOCK, style=MIXED, count=1))
    [question] = questions(done.answer)
    assert question.solution.startswith("A. It prints [1].") and "mark]" not in question.solution


async def test_a_ticked_question_that_is_not_confirmed_is_written_again():
    """Finding out who was wrong costs more than another question."""
    model = _ticked(1, solve=[
        "<results>none</results><fault>no option is right, it is 2.5</fault>",
        "<results>B</results><fault>two options are right</fault>",
        "<results>B</results><fault>none</fault>",
    ])
    done = await _build(model, TICKED)
    assert model.work() == ["write", "solve"] * 3
    assert len(questions(done.answer)) == 1 and "a second time before" in done.answer
    _, second, third = (user for job, user in model.asked if job == "write")
    assert "the solution says B, and who solved it none of them. no option is right" in second
    assert "two options are right" in third and "no option is right" not in third


async def test_a_question_that_nobody_gets_to_the_end_of_is_written_again():
    """Two examiners thought about it until their time was over. The circuit was
    missing, and it was printed with a note."""
    model = _model(solve=["", "", SOLVED])
    done = await _build(model)
    assert model.work() == ["write", "solve", "solve", "write", "solve", "compare"]
    _, again = (user for job, user in model.asked if job == "write")
    assert "did not get to the end" in again and "a second time before" in done.answer
    # After the last try it is printed all the same, and that is said.
    done = await _build(_model(solve=""))
    assert len(questions(done.answer)) == 1 and "not checked a second time" in done.answer
    # When there is nobody to ask, another question would change nothing.
    await _build(model := _model(solve=RuntimeError("down")))
    assert model.work() == ["write", "solve"]


async def test_a_paper_that_has_used_its_tokens_comes_to_an_end():
    """One paper of five questions went round and round until it had used 296,000
    tokens, a reader's whole day."""
    class Meter:
        def __init__(self, model: Model) -> None:
            self.model = model

        @property
        def totals(self) -> tuple[int, int]:
            return 1000 * len(self.model.asked), 0

    wrong = _question(solution=SOLUTION.replace("8 V", "4 V"))
    never = {
        "write": wrong, "correct": wrong, "rule": "<ruling>(a) | 6 V | neither</ruling>",
        "compare": "<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>",
    }
    model = _model(**never)
    done = await _build(model, meter=Meter(model), question_tokens=4000)
    # What was begun is finished, and it is printed with what is known about it.
    assert model.work() == ["write", "solve", "compare", "rule", "rule"]
    assert "Not settled" in done.answer
    # Without a limit, and for as long as there is something left, it goes on.
    for limit in (0, 60_000):
        model = _model(**never)
        await _build(model, meter=Meter(model), question_tokens=limit)
        assert model.work().count("write") == 3


@pytest.mark.parametrize("asks, left", [
    ("Choose standard resistor values (from the E12 series: 1.0, 1.2, 8.2 kΩ) for R1 and R2 that "
     "satisfy both conditions.", "Choose resistor values for R1 and R2 that satisfy both "
     "conditions."),
    ("Choose standard resistor values (E12 series: 1.0, 8.2 kΩ) and justify your choice.",
     "Choose resistor values and justify your choice."),
    ("Choose standard resistor values from the E12 series (10, 12, 15, and their multiples of 10). "
     "Justify it.", "Choose resistor values. Justify it."),
    ("Use a 9 V battery and standard resistors (1 kΩ, 2.2 kΩ, 3.3 kΩ, 10 kΩ) to get 3.0 V ± 0.1 V "
     "at a load (10 kΩ).", "Use a 9 V battery and resistors to get 3.0 V ± 0.1 V at a load "
     "(10 kΩ)."),
    ("Connect 5 base camps (A,B,C,D,E) at standard cost (in thousands).", None),
])
def test_nothing_is_designed_from_a_list_of_parts(asks, left):
    """Two examiners who search a list stop at different pairs."""
    plan = json.loads(_plan("design", "circuit"))
    for question in plan["sections"][0]["questions"]:
        question["asks"] = asks
    kinds = ("design", "circuit")
    design, circuit = read_plan(json.dumps(plan), kinds, Shape(2, 20, 30)).questions
    assert design.asks == (left or asks) and circuit.asks == asks


def test_a_mark_with_words_behind_it_is_a_mark():
    question = "(a) Find it. [6]"
    said = "**(a)** It is $1 + \\alpha$. [3] So it is **2.3**. [2; bold answer]"
    assert settle_marks(question, said) == said.replace("[3]", "[4]").replace("; bold answer", "")
    exact = "**(a)** 14 is in row 0 [2 for the table] and 24 in row 3. [4]"
    assert settle_marks(question, exact) == exact
    assert settle_marks(question, exact.replace("[4]", "[2]")) \
        == "**(a)** 14 is in row 0 [3] and 24 in row 3. [3]"


def test_a_writer_who_asks_itself_a_question_is_heard():
    said = "The 4 Ω resistor is in parallel with the 6 Ω and 12 Ω in series? Actually with the"
    assert untidy(f"{said} source shorted they are in parallel: 4 Ω.")
    assert not untidy("What is actually measured is the voltage. The rise is actually linear.")


async def test_an_unfinished_check_is_better_than_two_results():
    model = _model(
        solve=["", "", SOLVED], rule="<ruling>(a) | 6 V | neither</ruling>",
        compare="<comparison>(a) | colleague: 8 V | scheme: 4 V | differ</comparison>",
    )
    done = await _build(model)
    assert model.work().count("write") == 3 and "Not settled" not in done.answer
    assert "not checked a second time" in done.answer


async def test_a_ticked_question_nobody_agrees_on_is_left_out():
    """One with working is printed with a note. Here the letter is all there is."""
    model = _ticked(
        4, solve=lambda user: f"<results>{'C' if 'What is 2' in user else 'B'}</results>",
    )
    done = await _build(model, TICKED)
    assert len(questions(done.answer)) == 3 and "What is 2" not in done.answer
    assert "1 more question could not be written" in done.answer
    model = _ticked(1, solve="<results>C</results>")
    with pytest.raises(RuntimeError, match="no question could be written"):
        await _build(model, TICKED)
    assert model.jobs().count("write") == 3


async def test_a_wrong_sum_behind_an_option_is_not_printed():
    """Nobody reads the solution of a ticked question before it is printed."""
    slip = _mcq("Topic: Topic 3\n").replace("It is 6", "It is 6. C) 3 × 4 = 9")
    model = _ticked(1, write=[slip, _mcq])
    done = await _build(model, TICKED)
    assert "3 × 4" not in done.answer
    assert "3 * 4 = 9 (the left side comes to 12)" in \
        [user for job, user in model.asked if job == "write"][1]


OPTIONS = "What stands across R2?\nA) 3 V\nB) 9 V\nC) 4 V\nD) 12 V"


@pytest.mark.parametrize("about_the_others", [
    "A) is the voltage across R1, $12 \\times 1/4 = 3$ V.",
    "C) is a current of 4 mA and no voltage.",  # no sum to look at
    "D) forgets that the current is $12/4 = 3$ mA, so nothing is lost: 12 - 0 = 12 V.",
])
def test_reasons_behind_wrong_options_that_hold(about_the_others):
    assert slips(OPTIONS, f"B. $12 \\times 3/4 = 9$ V.\n\n{about_the_others}") == []


@pytest.mark.parametrize("said, found", [
    ("A) halves the voltage: 12 / 2 = 6 V.", "option A does not give 3 V"),
    ("C) swaps the two: 12 × 1/4 = 4 V.", "this sum is wrong: 12 * 1/4 = 4 V"),
])
def test_reasons_behind_wrong_options_that_do_not_hold(said, found):
    assert found in "; ".join(slips(OPTIONS, f"B. $12 \\times 3/4 = 9$ V.\n\n{said}"))


def test_an_elasticity_may_lose_its_minus():
    asked = "How large is it?\nA) 1.22\nB) 1"
    assert slips(asked, "A. $(-100/450)/(2/11) = 1.22$.\nB) (-100/500)/(2/10) = 1.") == []


def test_two_pairs_are_no_matching_question():
    pairs = "1) Merge sort\n2) Insertion sort\n3) Heap sort\n4) Quick sort\n\na) n\nb) n log n"
    assert faults("matching", pairs, "1-b, 2-a, ...") == ""
    assert faults("matching", re.sub(r"(\d\))", r"(\1", pairs), "(1)-b, (2)-a, ...") == ""
    two = pairs.replace("3) Heap sort\n4) Quick sort\n", "")
    assert "fewer than four" in faults("matching", two, "1-b, 2-a")


async def test_blanks_and_pairs_are_compared_and_not_ruled_on():
    said = {"plan": _plan("fill"),
            "write": _question("The voltage is shared in _____.", "**Series**.")}
    request = PaperRequest(MOCK, style=MIXED, count=4)
    model = _model(**said)
    assert "a second time before" in (await _build(model, request)).answer
    assert model.work() == ["write", "solve", "compare"]
    other = "<comparison>(a) | colleague: parallel | scheme: series | differ</comparison>"
    model = _model(**said, compare=[other, SAME])
    assert "a second time before" in (await _build(model, request)).answer
    assert model.work() == ["write", "solve", "compare"] * 2


@pytest.mark.parametrize("options", [
    "A) 2 B) 4 C) 6 D) 8", "Options: (A) 2, (B) 4, (C) 6, (D) 8.", "Options: A. 2, B. 4, C. 6",
])
def test_the_plan_gives_no_options(options):
    """Given them, the writer makes up a mistake behind each of the numbers."""
    def planned(kind: str, asks: str) -> str:
        reply = json.dumps({"questions": [{"kind": kind, "asks": asks}]})
        return read_plan(reply, (kind,), Shape(1, 2, 2)).questions[0].asks

    assert planned("mcq", f"The area of 2 by 2. {options}") == "The area of 2 by 2."
    assert planned("mcq", "Does plan A, plan B or plan C win?") \
        == "Does plan A, plan B or plan C win?"
    assert planned("problem", f"Three tanks. {options}") == f"Three tanks. {options}"


async def test_formulas_of_a_ticked_question_are_maths():
    typed = _mcq("Topic: Topic 3\n").replace("It is 6", "It falls as e^{-t/τ} to 6")
    model = _ticked(1, write=[typed, _mcq])
    done = await _build(model, TICKED)
    assert "e^{" not in done.answer and model.jobs().count("write") == 2


async def test_a_question_is_worked_out_before_it_is_written():
    """Written first, its data had no answer, or a specification that no design
    could meet."""
    model = _model(write="<working>12 × 2/3 = 8, fine</working>" + _question())
    assert "fine" not in (await _build(model)).answer
    told = prompts.WRITE_SYSTEM.split("Reply with exactly this")[1]
    assert told.index("<working>") < told.index("<question>") < told.index("<solution>")


async def test_the_answer_is_worked_out_before_the_options():
    """Written first, the options were four values and the answer a fifth."""
    told = prompts.WRITE_SHORT_SYSTEM
    assert told.index("<working>") < told.index("<question>") < told.index("<solution>")
    planned = json.loads(_plan("mcq"))
    planned["sections"][0]["questions"][0]["asks"] = "the area of 2 by 2 A) 2 B) 4 C) 6 D) 8"
    model = _ticked(
        1, plan=json.dumps(planned), write=lambda user: "<working>2 × 2 = 4 <b></working>"
        + _mcq(user),
    )
    done = await _build(model, TICKED)
    assert "2 × 2" not in done.answer
    assert "What it is: the area of 2 by 2\n" in model.told("write")


async def test_a_reply_with_its_tags_mixed_up_is_not_printed():
    """"</question>" where the solution ends once printed four questions as one."""
    mixed = _mcq("Topic: Topic 1\n").replace("</solution>", "</question>")
    model = _ticked(1, write=[mixed + _mcq("Topic: Topic 2\n"), _mcq])
    done = await _build(model, TICKED)
    assert "<question>" not in done.answer and "What is 2" not in done.answer
    assert model.jobs().count("write") == 2


# -- when things go wrong --------------------------------------------------------------


async def test_papers_in_one_conversation_have_titles_of_their_own():
    request = PaperRequest(SOLVE, "dividers", count=1, titles=("circuits: mock exam",))
    assert (await _build(_model(), request)).answer.startswith("# Circuits: mock exam (2)\n")
    request = replace(request, titles=("Circuits: mock exam", "Circuits: mock exam (2)"))
    assert (await _build(_model(), request)).answer.startswith("# Circuits: mock exam (3)\n")


async def test_a_question_that_fails_does_not_take_the_paper_with_it():
    def write(user: str):
        return RuntimeError("provider down") if "Topic 2" in user else _question()

    done = await _build(
        _model(plan=_plan("circuit", "circuit", "circuit"), write=write),
        PaperRequest(SOLVE, "x", count=3),
    )
    assert [q.number for q in questions(done.answer)] == [1, 2]  # numbered as printed
    assert "1 more question could not be written" in done.answer


async def test_nothing_written_is_an_error_not_an_empty_paper():
    with pytest.raises(RuntimeError, match="provider down"):
        await _build(_model(write=RuntimeError("provider down")))


async def test_a_plan_that_cannot_be_read_is_asked_for_again_then_made_here():
    model = _model(plan=["Here is a plan: ...", _plan("circuit")])
    await _build(model)
    assert "not one JSON object" in model.asked[1][1]
    done = await _build(_model(plan="no plan"), PaperRequest(SOLVE, "dividers", count=2))
    assert len(questions(done.answer)) == 2


async def test_documents_that_do_not_teach_it_get_no_paper():
    done = await _build(_model(plan=json.dumps({"covered": False, "sections": []})))
    assert "dividers" in done.answer and not is_practice(done.answer)
    assert done.sources == []

    async def nothing(query, k):
        return []

    model = _model()
    done = await _build(model, search=nothing)
    assert model.asked == [] and not is_practice(done.answer)


async def test_no_two_questions_start_from_the_same_numbers():
    """Left alone, a model makes every search tree from 50, 30, 70, 20, 40.
    Given one row of numbers for the whole paper, it made five questions of the
    same ones, and given them with the plan in its hands, it kept the plan's."""
    model = _model(plan=_plan("problem", "problem", "circuit"))
    await _build(model, PaperRequest(SOLVE, "dividers", count=3))
    rows = re.findall(r"  - question \d: (.*); weights (.*)", model.told("plan"))
    assert len(rows) == 3 and len({keys for keys, _ in rows}) == 3
    # Also for a question whose plan names none. The values of a circuit are
    # those that parts are sold with.
    own = [u.split("take them from here: ")[1:] for job, u in model.asked if job == "write"]
    assert sorted(map(len, own)) == [0, 1, 1]


async def test_a_topic_keeps_the_rest_of_the_course_out():
    model = _model()
    await _build(model)
    assert 'asked for: "dividers". Every question is on that itself' in model.told("plan")
    await _build(whole := _model(), PaperRequest(MOCK, count=1))
    assert "On the whole course" in whole.told("plan")


async def test_a_paper_of_one_kind_is_planned_again():
    model = _model(plan=[_plan(*["circuit"] * 4), _plan("circuit", "table", "graph", "design")])
    await _build(model, PaperRequest(MOCK, count=4))
    assert model.jobs()[:2] == ["plan", "plan"]
    assert "it uses 1 kind of question" in model.asked[1][1]
    # Problems on one topic may well all be of its kind.
    model = _model(plan=_plan(*["circuit"] * 4))
    await _build(model, PaperRequest(SOLVE, "Thevenin", count=4))
    assert model.jobs().count("plan") == 1


async def test_the_reader_sees_the_questions_in_order_as_they_are_ready():
    async def slow_first(messages, config=None):
        if messages[0][1] == prompts.WRITE_SYSTEM and "Topic 1" in messages[1][1]:
            await asyncio.sleep(0.05)
        return await model.ainvoke(messages, config)

    model = _model(plan=_plan("circuit", "circuit"))
    slow = type("Slow", (), {"ainvoke": staticmethod(slow_first)})()
    channel = LiveChannel()
    with use_channel(channel):
        done = await _build(slow, PaperRequest(SOLVE, "x", count=2))
    shown = "".join(event.data for event in channel.drain() if event.kind == "token")
    assert shown.index("### Q1") < shown.index("### Q2")
    assert [q.number for q in questions(done.answer)] == [1, 2]


# -- past papers -----------------------------------------------------------------------

CARDS = [
    {"file": "smith23.pdf", "path": "up/1_smith23.pdf", "course": "Circuit Theory",
     "lecturer": "Dr Smith", "year": "2023", "term": "", "kind": "final", "total_marks": 60,
     "duration": "2 hours",
     "questions": [{"number": n, "format": "calc", "topic": "Thevenin"} for n in
                   ("1a", "1b", "2", "3", "4")]},
    {"file": "lee22.pdf", "path": "up/2_lee22.pdf", "course": "Circuit Theory",
     "lecturer": "Dr Lee", "year": "2022", "term": "", "kind": "midterm", "total_marks": 30,
     "duration": "1h", "questions": [{"number": str(n), "format": "mcq", "topic": "KCL"}
                                     for n in range(1, 21)]},
]


def test_a_topic_can_name_a_lecturer_a_year_and_a_subject():
    assert papers_for(CARDS, "Dr Smith") == ([CARDS[0]], "")
    assert papers_for(CARDS, "Dr Lee 2022 mesh analysis") == ([CARDS[1]], "mesh analysis")
    assert papers_for(CARDS, "mesh analysis") == (CARDS, "mesh analysis")
    assert papers_for(CARDS, "") == (CARDS, "")


def test_the_paper_has_the_shape_of_the_past_ones():
    assert shape_of(PaperRequest(MOCK), CARDS[:1]) == Shape(4, 60, 120)
    assert shape_of(PaperRequest(MOCK, count=6, minutes=90), CARDS[:1]) == Shape(6, 60, 90)
    # Twenty ticked questions say nothing about how many written ones to set.
    assert shape_of(PaperRequest(MOCK), CARDS[1:]).questions == 5
    assert shape_of(PaperRequest(MOCK, style=PAST), CARDS[1:]).questions == 20
    assert shape_of(PaperRequest(SOLVE), []) == Shape(3, 30, 60)
    # Six short ones at two marks, four written ones at twelve.
    assert shape_of(PaperRequest(MOCK, style=MIXED), []).marks == 60


async def test_a_mock_says_which_papers_it_follows():
    model = _model(plan=_plan("circuit", "table", "graph", "design"))
    done = await _build(model, PaperRequest(MOCK, "Dr Smith", style=CLASSICAL), cards=CARDS)
    assert "**Modelled on:** 1 past paper by Dr Smith (2023) [source: exam-papers]" in done.answer
    assert "smith23.pdf" in model.asked[0][1] and "lee22.pdf" not in model.asked[0][1]
    done = await _build(_model(), PaperRequest(MOCK, count=1), cards=[])
    assert "no past papers yet" in done.answer


# -- small parts -----------------------------------------------------------------------


def test_marks_add_up_to_the_paper():
    assert sum(share_marks([1, 1, 1], 50, [3, 3, 3])) == 50
    assert share_marks([10, 12, 8], 30, [3, 3, 3]) == [10, 12, 8]
    assert share_marks([10, 12, 9], 30, [3, 3, 3]) == [10, 12, 9]  # near enough, and rounder
    assert min(share_marks([100, 1], 20, [3, 3])) == 3


@pytest.mark.parametrize("title", [
    "Section A: Short questions (18 marks)", "Section A: Short questions · 18 marks",
    "Section A: Short questions [1 mark]", "Section A: Short questions",
])
def test_the_marks_of_a_section_are_added_up_and_not_planned(title):
    section = {"title": title, "questions": [{"kind": "problem", "asks": "a tank"}]}
    plan = read_plan(json.dumps({"sections": [section]}), ("problem",), Shape(1, 10, 20))
    assert plan.questions[0].section == "Section A: Short questions"


def test_steps_that_do_not_add_up_are_settled():
    question = "(a) Find x. [2]\n\n(b) Find y. [3]"
    bad = "**(a)** Law [1] so [1] $x = 2$ [1]\n\n**(b)** values[1] = 4 [3]"
    assert settle_marks(question, bad) \
        == "**(a)** Law [0.5] so [0.5] $x = 2$ [1]\n\n**(b)** values[1] = 4 [3]"
    # A program's lists are not marks.
    code = "**(a)** Law [2]\n```python\nx = [1]\n```"
    assert settle_marks(question, code) == code


def test_a_list_is_no_mark():
    """"The chain is [515]" came out as "The chain is [1]"."""
    said = "**(a)** `[1]` and [12, 78] are merged with [56]. [1]\n\nThe chain is [515]. [1]"
    assert settle_marks("(a) Merge them. [2]", said) == said


@pytest.mark.parametrize("given, said", [
    (3, "Law [1], so $x = 2$ [2]"),
    (2, "[1 mark for the table] then $x$ [1]"),  # with a reason
    (2, "x [1]\nso y [1]"),
])
def test_marks_that_add_up_stay(given, said):
    assert settle_marks(f"(a) Find it. [{given}]", f"**(a)** {said}") == f"**(a)** {said}"


def test_a_part_says_once_what_it_is_worth():
    """A total next to its steps makes eight marks out of four."""
    begins = "**(a)** [6]  \nThe law.\nA [1]\nB [1]\nC [1]\nD [1]"
    settled = settle_marks("(a) Fill it in. [6]", begins)
    assert settled.startswith("**(a)**  \nThe law.\nA [") and "[6]" not in settled
    assert sum(map(int, re.findall(r"\[(\d)\]", settled))) == 6
    assert settle_marks("(a) Draw it. [4]", "**(a)** [4] The tree.") == "**(a)** [4] The tree."
    assert settle_marks("(a) Draw it. [4]", "**(a)** The tree. [4] marks: for the order.") \
        == "**(a)** The tree. [4]: for the order."
    question = "(a) Draw it. [4]\n\n(b) Find x. [2]"
    assert settle_marks(
        question, "**(a)** [4]\n- axes [2]\n- curve [2]\n\n**(b)** Law [1], x = 3 [1]. In all [2]"
    ) == "**(a)**\n- axes [2]\n- curve [2]\n\n**(b)** Law [1], x = 3 [1]. In all"


@pytest.mark.parametrize("said, settled", [
    # What a scheme says about its marks in words is not a step, and gives none.
    ("Dijkstra [1].\nTable [1].\n[1] for each correct row, total [4]. Total for (a): 4 marks.",
     "Dijkstra [2].\nTable [2]."),
    ("Row one [2], [2].\nThe others (each row earns 1 mark, 4 × 1 mark = 4 marks):",
     "Row one [2], [2].\nThe others:"),
    ("One [1]\nTwo [1]\nThree [1]. (Mark for each point.)", "One [1]\nTwo [1]\nThree [2]."),
    ("Law (2 marks), result (2 marks)", "Law [2], result [2]"),
    # Nor is it printed when the steps add up without it.
    ("Dijkstra [1]\n[3] for the chains (1 mark per chain)", "Dijkstra [1]\n[3] for the chains"),
    ("One [1]\nTwo [1]\nThree [2]\nTotal: [4].", "One [1]\nTwo [1]\nThree [2]"),
    ("The table [4]\n[–1] if it has no header.\nOr award 4 marks for a list.\nAccept 7.",
     "The table [4]\nAccept 7."),
    ("Each state earns [1] (there are 2). The last one [2]\nThe path [2]",
     "The last one [2]\nThe path [2]"),
    # Words that only sound like it.
    ("Total resistance: 4 Ω [1]\nThey add up to 3 A in total [1]",
     "Total resistance: 4 Ω [2]\nThey add up to 3 A in total [2]"),
])
def test_remarks_about_marks_are_no_marks(said, settled):
    assert settle_marks("(a) Find it. [4]", f"**(a)** {said}") == f"**(a)** {settled}"


@pytest.mark.parametrize("steps, given, shared", [
    ([1, 1, 1, 1, 1, 1], 7, [1, 1, 1, 1, 1, 2]),  # what is left over goes to the result
    ([1] * 8, 4, [0.5] * 8),
    ([2, 2, 1], 4, [1, 2, 1]),
    ([3, 1], 6, [4, 2]),
    ([1, 0.5], 2, [1.5, 0.5]),
    ([1, 1], 1, [0.5, 0.5]),
])
def test_the_steps_of_a_part_share_its_marks(steps, given, shared):
    said = "".join(f" step [{s:g}]" for s in steps)
    settled = settle_marks(f"(a) Find x. [{given}]", f"(a){said}")
    assert settled == "(a)" + "".join(f" step [{s:g}]" for s in shared)


def test_a_part_with_more_steps_than_half_marks_keeps_its_total():
    assert settle_marks("(a) Find x. [1]", "(a) one [1] two [1] three [1]") \
        == "(a) [1] one two three"
    # And nothing of what the marks were for.
    assert settle_marks(
        "(a) Hash them. [1]",
        "(a) The table:\n[1] for the indices, [1] for the chains, [1] for 5.\nDone.",
    ) == "(a) [1] The table:\nDone."


def test_text_is_put_into_one_form():
    assert tidy(r"\(V = IR\) and \[P = VI\]") == "$V = IR$ and $$P = VI$$"
    assert tidy("**Question 3:** Find x") == "Find x"
    assert tidy("This question is worth 11 marks.\n\nA pharmacy has ...") == "A pharmacy has ..."
    assert tidy("## Part one\ntext") == "**Part one**  \ntext"
    # Lines of working stay lines; tables, lists, code and maths are blocks already.
    assert tidy("x = 2\ny = 3\n\ndone") == "x = 2  \ny = 3\n\ndone"
    assert tidy("Data:\n| a |\n|---|\n| 1 |") == "Data:\n\n| a |\n|---|\n| 1 |"
    # What follows a list is not part of its last item, unless it is set in.
    assert tidy("- B: 3\n- D: 10\nVisited: C.") == "- B: 3\n- D: 10\n\nVisited: C."
    assert tidy("1. one\n   more\n2. two\n") == "1. one\n   more\n2. two"
    code = "```python\n# not a heading\nx = 1\n```"
    assert tidy(code) == code
    # Behind the end of a block, a mark would keep it open to the end of the page.
    assert tidy(f"The line:\n{code} [2]\nDone.") == f"The line:\n{code}\n[2]  \nDone."
    # The parts of every question look the same.
    assert asked("**(a)** Find x. [2]\n\n(b) Find **(a)** again.") \
        == "(a) Find x. [2]\n\n(b) Find **(a)** again."


def test_an_index_typed_as_html_is_a_formula():
    """A table had columns called "v<sub>C</sub>(t)", tags and all."""
    assert tidy("| v<sub>C</sub>(t) | V<sub>Th</sub> |") == "| $v_{C}$(t) | $V_{Th}$ |"
    assert tidy("CO<sub>2</sub> at 10<sup>-3</sup> bar") == "$\\mathrm{CO}_{2}$ at $10^{-3}$ bar"
    assert tidy("one<br>two") == "one two"
    for kept in ("$x_1$ and `a<sub>b</sub>`", "if a < b and c > d"):
        assert tidy(kept) == kept


@pytest.mark.parametrize("said, kept", [
    (r"Solving $ \frac{75}{R} \ge 4.5$ for R.", r"Solving $\frac{75}{R} \ge 4.5$ for R."),
    (r"So $\beta $ and $ \alpha $ hold.", r"So $\beta$ and $\alpha$ hold."),
    (r"$x$ is \alpha times $y$", None),  # what stands between two formulas is none
    ("It costs $5 and $6, then $ 7 and $ 8.", None),
    (r"`$ \alpha $` is code.", None),
])
def test_a_space_inside_the_dollar_signs_hides_no_formula(said, kept):
    """It was printed as it stands, commands and all."""
    assert tidy(said) == (kept or said)


def test_a_bar_in_a_formula_ends_no_cell():
    """$|Z|$ made three cells out of one, and the table lost its last column."""
    assert tidy("| Size | $|Z|$ | ? | $\\Omega$ |") == "| Size | $\\vert Z\\vert$ | ? | $\\Omega$ |"
    for fine in ("| 5 $ | 6 $ |", "| $5 | $6 |", "| $\\|v\\|$ | 2 |", "The size $|Z|$ is"):
        assert tidy(fine) == fine


def test_the_situation_comes_before_the_first_part():
    """Its data stood in the examiner's working only, and the question asked for
    "the Thevenin equivalent across the 6 Ω resistor" of nothing."""
    bare = QUESTION[QUESTION.index("(a)"):]
    assert "begins with part (a)" in missing("problem", bare, SOLUTION)
    assert not missing("problem", QUESTION, SOLUTION) and not missing("problem", "Find x.", "2")


def test_a_tree_is_not_typed_with_strokes():
    typed_tree = "A tree:\n```\n   30\n  /  \\\n15    50\n```\n(a) Find 15. [2]"
    assert "draws with characters" in missing("code", typed_tree, "x")
    assert "draws with characters" in missing("problem", "Draw it.", typed_tree)
    for fine in ("```\na / b\n```", "```python\n/\n```", "```network\n30 -> 15\n30 -> 50\n```"):
        assert not missing("problem", f"See this.\n{fine}", "x")


def test_a_cell_of_a_table_holds_no_figure():
    """Its lines would run out of the table and over the page."""
    table = "| Slot | Tree |\n|---|---|\n| 1 | ```network\n15 -> 8\n``` |"
    for question, solution in ((table, "x"), ("Draw them.", table)):
        assert "a cell of a table" in faults("table", question, solution)
    below = f"| Slot |\n|---|\n| 1 |\n\n{CIRCUIT}"
    assert faults("table", below, "x") == ""


@pytest.mark.parametrize("said, printed", [
    ("Answer every question and show your working. No calculators.",
     "Answer every question and show your working."),
    ("أجب عن جميع الأسئلة. الكتاب مغلق.", "أجب عن جميع الأسئلة."),
    ("Show your working", "Show your working"), ("", ""), (None, ""),
])
def test_a_paper_has_no_rules_that_nobody_asked_for(said, printed):
    plan = read_plan(_plan("problem", instructions=said), ("problem",), Shape(1, 10, 20))
    assert plan.instructions == printed


def test_plans_are_read_generously_and_refused_clearly():
    shape = Shape(2, 20, 40)
    plan = read_plan("Sure!\n" + _plan("numerical", "program"), ("problem", "code"), shape)
    assert [q.kind for q in plan.questions] == ["problem", "code"]
    assert len(read_plan(_plan(*["problem"] * 5), ("problem",), shape).questions) == 2
    with pytest.raises(ValueError, match="no questions"):
        read_plan('{"sections": []}', ("problem",), shape)
    with pytest.raises(NotTaught):
        read_plan('{"covered": false}', ("problem",), shape)
