"""Exam work in a conversation: understood from a command or from plain words,
then screened, billed and remembered like any answer (graphrag/exams/jobs.py
and its place in `/query`)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from test_exam_marking import PAPER, SOURCE, _q
from test_query_billing import bookings  # noqa: F401
from test_router_flow import _client, _CountingService, _Guard, _route

from graphrag.agent.router import build_messages, parse_decision
from graphrag.api.routers import query as q
from graphrag.config.settings import ExamsCfg
from graphrag.exams.jobs import job_for, read_off, run_job, worth_remembering
from graphrag.exams.request import EXPLAIN, MARK, MOCK, SOLVE, TEST, ExamJob, Practice
from graphrag.exams.request import PAPER as WRITE
from graphrag.safety.guardrails import GuardVerdict
from graphrag.usage import TokenMeter

PRACTICE = Practice(PAPER, (SOURCE,))


# -- what a message wants -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "wants"),
    [
        ("1B, 2 True", "answers"),
        ("1) b 2) a 3) c", "answers"),
        ("Q1: V = 8 V\nbecause of the divider", "answers"),
        ("explain Q3", "about"),
        ("a hint for 1b?", "about"),
        ("explain Q9", ""),  # there is no Q9
        ("what is a phasor?", ""),
        ("thanks", ""),
    ],
)
def test_without_a_router_only_what_is_plain_is_read(asked, wants):
    assert read_off(asked, PRACTICE) == wants
    assert read_off(asked, None) == ""


def test_a_plain_request_for_a_paper_is_read_like_a_command():
    job = job_for("paper", "Dr Smith 6 questions hard", "x", "", None, past_papers=True)
    assert (job.kind, job.paper.kind, job.paper.topic) == (WRITE, MOCK, "Dr Smith")
    assert (job.paper.count, job.paper.difficulty) == (6, "hard")
    # Nothing to model it on: a test on the course.
    assert job_for("paper", "", "x", "", None, past_papers=False).paper.kind == TEST
    assert job_for("problems", "RC circuits", "x", "", None, past_papers=True).paper.kind == SOLVE


def test_answers_need_questions():
    assert job_for("answers", "", "1B", "", None, past_papers=False) is None
    assert job_for("answers", "", "1B", "", PRACTICE, past_papers=False).kind == MARK
    job = job_for("about", "", "and part b?", "Explain 1b", PRACTICE, past_papers=False)
    assert (job.kind, job.text, job.understood) == (EXPLAIN, "and part b?", "Explain 1b")
    assert job_for("", "", "what is osmosis", "", PRACTICE, past_papers=True) is None


def test_the_router_is_told_about_the_practice_questions():
    with_it = str(build_messages("1B, 2 True", None, None, practice="Q1 · Circuit · A source"))
    assert "Q1 · Circuit · A source" in with_it
    assert "Q1 · Circuit" not in str(build_messages("1B, 2 True", None, None))
    decision = parse_decision(json.dumps({
        "route": "chat", "practice": "paper", "topic": "circuits 5 hard", "reply": "Sure!",
    }), "make me an exam")
    # A request for a paper is never small talk, whatever the model called it.
    assert (decision.route, decision.practice) == ("documents", "paper")
    assert decision.topic == "circuits 5 hard" and not decision.reply
    assert parse_decision('{"route": "documents", "practice": "poem"}', "x").practice == ""


def test_memory_gets_the_outline_of_a_paper_and_the_whole_of_anything_else():
    assert len(worth_remembering(PAPER)) < len(PAPER) / 2
    assert worth_remembering("# 7 of 10 marks") == "# 7 of 10 marks"


# -- the guard over long work -------------------------------------------------------------


def test_a_long_paper_is_read_in_pieces_that_join_back():
    text = "# Title\n\n" + "".join(f"### Q{n} · Problem\n{'x' * 900}\n\n" for n in range(40))
    pieces = q._pieces(text)
    assert "".join(pieces) == text and len(pieces) > 1
    assert all(len(p) <= q._PIECE_CHARS for p in pieces)
    assert all(p.startswith("### Q") for p in pieces[1:])  # cut where a question starts
    one = "### Q1\n" + "line of working\n" * 3000
    assert "".join(q._pieces(one)) == one and max(map(len, q._pieces(one))) <= q._PIECE_CHARS
    assert q._pieces("") == []


async def test_work_is_screened_for_harm_but_not_for_new_numbers():
    ungrounded = GuardVerdict(action="block", refusal_message="No.", reasons=["ungrounded"],
                              categories=[{"category": "ungrounded", "action": "block"}])
    text, outcome, note = await q._screen_work(_Guard(ungrounded), "x", "V = 8 V", None)
    assert (text, outcome, note) == ("V = 8 V", "ok", None)
    harm = GuardVerdict(action="block", refusal_message="No.", reasons=["violence"],
                        categories=[{"category": "violence", "action": "block"}])
    text, outcome, note = await q._screen_work(_Guard(harm), "x", "bad", None)
    assert (text, outcome) == ("No.", "blocked") and note is not None
    masked = GuardVerdict(action="redact", sanitized_output="mail [EMAIL]", reasons=["pii"],
                          modified=True)
    text, outcome, _ = await q._screen_work(_Guard(masked), "x", "mail a@b.c", None)
    assert (text, outcome) == ("mail [EMAIL]", "redacted")


# -- through /query ------------------------------------------------------------------------


class _Examiner:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    async def ainvoke(self, messages, config=None):
        self.asked.append(messages)
        for meter in (config or {}).get("callbacks", []):
            meter.input_tokens += 300
            meter.output_tokens += 50
        return AIMessage(self.reply)


class _Service(_CountingService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.remembered = []

    async def remember(self, asked, answered, thread_id, user_id, shelf):
        self.remembered.append((asked, answered))


@pytest.fixture
def conversation(monkeypatch):
    """A conversation whose last answer was a practice paper."""
    async def practice(db, thread_id, asked=""):
        return PRACTICE

    monkeypatch.setattr(q, "last_practice", practice)


def _marked(service, examiner, body, *, router=None, guard=None):
    client = _client(service, router=router, guard=guard)
    client.app.state.container.__dict__["second_examiner_llm"] = examiner
    response = client.post("/query", json={"stream": False, **body},
                           headers={"Authorization": "Bearer " + _key()})
    assert response.status_code == 200, response.text
    return response.json()


def _key() -> str:
    from test_query_billing import USER_KEY

    return USER_KEY


def test_answers_in_a_conversation_are_marked_not_looked_up(conversation, bookings):  # noqa: F811
    """ "Q1: 8 V" matches no passage, so the gate used to refuse it."""
    service, examiner = _Service(top_score=0.0), _Examiner(_q(1, 6, "Half") + _q(2, 8))
    done = _marked(service, examiner, {"question": "Q1: 8 V\nQ2: 5\nQ3: B"})
    assert "# 15 of 19 marks" in done["answer"]
    assert service.answered == 0  # the agent never ran
    assert [s["source"] for s in done["sources"]] == [SOURCE.source]
    assert service.remembered[0][0].startswith("Q1: 8 V")
    assert bookings and bookings[-1]["tokens"] >= 50  # and it is paid for


def test_the_mark_command_needs_no_passage_either(conversation, bookings):  # noqa: F811
    service = _Service(top_score=0.0)
    done = _marked(service, _Examiner(_q(1, 6)), {
        "question": "/mark Q1: 8 V", "command": "mark"})
    assert "# 6 of 10 marks" in done["answer"]


def test_marking_with_nothing_to_mark_says_how_to_start(bookings):  # noqa: F811
    done = _marked(_Service(top_score=0.0), _Examiner(""), {
        "question": "/mark Q1: 8 V", "command": "mark"})
    assert "no practice questions in this conversation yet" in done["answer"]


def test_an_ordinary_question_still_goes_to_the_agent(conversation, bookings):  # noqa: F811
    service = _Service(top_score=0.9)
    _marked(service, _Examiner(""), {"question": "What is a phasor?"},
            router=_route("documents", standalone="What is a phasor?"))
    assert service.answered == 1 and service.remembered == []


def test_a_blocked_report_is_neither_shown_nor_remembered(conversation, bookings):  # noqa: F811
    harm = GuardVerdict(action="block", refusal_message="I can't help with that.",
                        reasons=["violence"],
                        categories=[{"category": "violence", "action": "block"}])
    service = _Service(top_score=0.0)
    done = _marked(service, _Examiner(_q(1, 6)), {"question": "Q1: 8 V"}, guard=_Guard(harm))
    assert done["answer"] == "I can't help with that." and done["sources"] == []
    assert service.remembered == []


async def test_the_examiners_do_the_work_unless_another_model_was_picked():
    default, picked, examiner = _Examiner(""), _Examiner(_q(1, 6)), _Examiner(_q(1, 6))
    container = SimpleNamespace(
        settings=SimpleNamespace(exams=ExamsCfg()), llm=default,
        examiner_llm=examiner, second_examiner_llm=examiner,
    )
    for model, works in ((default, examiner), (None, examiner), (picked, picked)):
        before = len(works.asked)
        await run_job(
            ExamJob(MARK, text="Q1: 8 V"), container=container, service=None, tenant_id="t",
            shelf="s", cards=None, profile=None, practice=PRACTICE, history=[], model=model,
            meter=TokenMeter(),
        )
        assert len(works.asked) > before
    assert default.asked == []
