"""Exam cards against a real database: read after ingest on exam shelves only,
listed per shelf, and gone with their file. And the practice questions of a
conversation, found again when an answer to them arrives."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage
from sqlalchemy import delete, func, select

from graphrag.api.routers.query import _save_answer, _save_question, _save_turn
from graphrag.api.routers.shelves import exam_papers
from graphrag.db.engine import session_scope
from graphrag.db.models import ExamPaper, File, Message, Shelf, Thread, User
from graphrag.exams.store import last_practice, load_cards, read_file, read_shelf

from .conftest import requires_db

pytestmark = [pytest.mark.integration, requires_db]  # asyncio_mode = "auto"

PAPER = {
    "is_exam": True, "course": "BIO 101", "lecturer": "Dr. Haddad", "year": "2023",
    "term": "Fall", "kind": "final", "total_marks": 50, "duration": "2 hours",
    "questions": [{"number": "1", "gist": "Define osmosis", "format": "short",
                   "topic": "osmosis", "marks": 5}],
}


class _Llm:
    def __init__(self, reply: dict) -> None:
        self.reply, self.calls = reply, 0

    async def ainvoke(self, messages, config=None):
        self.calls += 1
        return AIMessage(content=json.dumps(self.reply))


class _Graph:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def document_text(self, source: str, max_chars: int = 60_000) -> str:
        self.asked.append(source)
        return "Final exam. Dr. Haddad. Q1 Define osmosis (5 marks)."


def _container(reply: dict = PAPER):
    graph = _Graph()
    tenants: list = []

    def tenant(tenant_id, shelf=None):
        tenants.append((tenant_id, shelf))
        return SimpleNamespace(graph_store=graph)

    return SimpleNamespace(extractor_llm=_Llm(reply), tenant=tenant, graph=graph,
                           tenants=tenants)


async def _setup(db, shelf_name: str, preset: str = "general"):
    async with session_scope(db) as s:
        user = User(email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash="x",
                    tenant_id=f"t-{uuid.uuid4().hex[:8]}", status="active")
        s.add(user)
        await s.flush()
        shelf = Shelf(user_id=user.id, name=shelf_name, slug=shelf_name.lower().replace(" ", "-"),
                      preset=preset)
        s.add(shelf)
        await s.flush()
        files = []
        for name in ("Final_2023.pdf", "Midterm_2022.pdf"):
            f = File(id=uuid.uuid4().hex[:16], user_id=user.id, shelf_id=shelf.id, name=name,
                     path=f"data/uploads/{uuid.uuid4().hex[:8]}.pdf", chunks=3,
                     status="ingested")
            s.add(f)
            files.append(f.id)
        return user.id, user.tenant_id, shelf.slug, files


async def test_a_paper_on_an_exam_shelf_is_read_into_a_card(db):
    owner, tenant, slug, (first, _) = await _setup(db, "Exams")
    container = _container()
    card = await read_file(container, db, first)
    assert card["lecturer"] == "Dr. Haddad"
    assert container.tenants == [(tenant, slug)]  # the shelf's own corpus
    cards = await load_cards(db, owner, slug)
    assert [c["file"] for c in cards] == ["Final_2023.pdf"]
    assert cards[0]["questions"][0]["topic"] == "osmosis"


async def test_other_shelves_are_left_alone(db):
    _, _, _, (first, _) = await _setup(db, "Biology")
    container = _container()
    assert await read_file(container, db, first) is None
    assert container.extractor_llm.calls == 0  # no model call for a non-exam shelf


async def test_a_file_that_is_not_a_paper_is_remembered_and_not_listed(db):
    owner, _, slug, (first, _) = await _setup(db, "Biology", preset="exam")
    container = _container({"is_exam": False})
    assert await read_file(container, db, first) is None
    assert await load_cards(db, owner, slug) == []
    async with session_scope(db) as s:
        row = await s.get(ExamPaper, first)
    assert row is not None and row.is_exam is False  # not read again next time


async def test_reading_a_shelf_reads_only_the_unread_files(db):
    owner, _, slug, files = await _setup(db, "Past papers")
    container = _container()
    await read_file(container, db, files[0])
    assert await read_shelf(container, db, owner, slug) == 1
    assert container.extractor_llm.calls == 2
    assert await read_shelf(container, db, owner, slug) == 0  # nothing left to read
    assert len(await load_cards(db, owner, slug)) == 2


async def test_cards_go_with_their_file_and_their_account(db):
    owner, _, slug, files = await _setup(db, "Exams")
    container = _container()
    for f in files:
        await read_file(container, db, f)
    async with session_scope(db) as s:
        await s.execute(delete(File).where(File.id == files[0]))
    assert len(await load_cards(db, owner, slug)) == 1
    async with session_scope(db) as s:
        await s.execute(delete(User).where(User.id == owner))
    async with session_scope(db) as s:
        left = (await s.execute(
            select(func.count()).select_from(ExamPaper).where(ExamPaper.user_id == owner)
        )).scalar_one()
    assert left == 0


async def test_one_account_never_sees_anothers_cards(db):
    owner, _, slug, files = await _setup(db, "Exams")
    await read_file(_container(), db, files[0])
    other, _, _, _ = await _setup(db, "Exams")
    assert await load_cards(db, other, slug) == []
    assert len(await load_cards(db, owner, slug)) == 1
    # A shelf name nobody has reaches nothing, not the default shelf's files.
    assert await load_cards(db, owner, "no-such-shelf") == []


async def test_the_page_is_told_which_papers_were_read(db):
    owner, _, slug, files = await _setup(db, "Exams")
    async with session_scope(db) as s:
        shelf = (await s.execute(select(Shelf.id).where(Shelf.user_id == owner))).scalar_one()
    user = SimpleNamespace(user_id=str(owner))
    before = await exam_papers(str(shelf), user=user, db=db)
    assert (before.papers, before.unread, before.reading) == ([], 2, False)

    await read_file(_container(), db, files[0])
    after = await exam_papers(str(shelf), user=user, db=db)
    assert after.unread == 1
    [paper] = after.papers
    assert (paper.file, paper.lecturer, paper.year) == ("Final_2023.pdf", "Dr. Haddad", "2023")
    assert (paper.kind, paper.total_marks, paper.questions) == ("final", 50, 1)

    other, _, _, _ = await _setup(db, "Exams")
    with pytest.raises(HTTPException) as refused:
        await exam_papers(str(shelf), user=SimpleNamespace(user_id=str(other)), db=db)
    assert refused.value.status_code == 404


# -- the practice questions of a conversation ---------------------------------------------

PRACTICE = "### Q1 · Problem · 5 marks\nFind x.\n\n> **Answer:** x = {x} [source: a.pdf]"


async def _conversation(db, *turns: tuple[str, str, list | None]) -> str:
    async with session_scope(db) as s:
        user = User(email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash="x",
                    tenant_id=f"t-{uuid.uuid4().hex[:8]}", status="active")
        s.add(user)
        await s.flush()
        thread = Thread(user_id=user.id, title="x")
        s.add(thread)
        await s.flush()
        for role, content, sources in turns:
            s.add(Message(thread_id=thread.id, role=role, content=content, sources=sources))
            await s.flush()
        return str(thread.id)


async def test_answers_go_with_the_last_practice_questions(db):
    passage = {"chunk_id": "c1", "source": "a.pdf", "snippet": "x is 5", "score": 0.9}
    thread = await _conversation(
        db,
        ("assistant", PRACTICE.format(x=1), None),
        ("assistant", PRACTICE.format(x=5), [passage]),
        # Newer, and no practice: a report, a plain answer, somebody quoting one.
        ("assistant", "# 3 of 5 marks\n\n### Question 1: 3 of 5", None),
        ("assistant", "It says > **Answer:** in the notes.", None),
        ("user", PRACTICE.format(x=9), None),
    )
    found = await last_practice(db, thread)
    assert "x = 5" in found.text
    assert [(c.source, c.text) for c in found.sources] == [("a.pdf", "x is 5")]


async def test_answers_to_an_older_paper_are_marked_against_that_paper(db):
    thread = await _conversation(
        db,
        ("assistant", "# Circuits\n\n" + PRACTICE.format(x=1), [{"source": "old.pdf"}]),
        ("assistant", "# Circuits (2)\n\n" + PRACTICE.format(x=5), [{"source": "new.pdf"}]),
    )
    older = await last_practice(db, thread, "/mark Circuits\nQ1: x = 1")
    assert "x = 1" in older.text and older.sources[0].source == "old.pdf"
    newer = await last_practice(db, thread, "/mark Circuits (2)\nQ1: x = 5")
    assert "x = 5" in newer.text and newer.sources[0].source == "new.pdf"
    assert "x = 5" in (await last_practice(db, thread, "Q1: x = 5")).text
    # The next paper does not take either name.
    assert newer.titles == ("Circuits (2)", "Circuits")


async def _title(db, thread: str) -> str:
    async with session_scope(db) as s:
        return (await s.get(Thread, uuid.UUID(thread))).title


async def test_a_conversation_is_named_after_its_paper(db):
    paper = "# Circuits: mock exam\n\n" + PRACTICE.format(x=5)
    asked = "/mock Dr Haddad, Thevenin equivalents, 5 questions, hard, classical"

    async def ask(name: str, question: str, answer: str) -> str:
        thread = await _conversation(db)
        async with session_scope(db) as s:
            (await s.get(Thread, uuid.UUID(thread))).title = name
        await _save_question(db, thread, question)
        await _save_answer(db, thread, question, answer, [], "m")
        return await _title(db, thread)

    assert await ask("New chat", asked, paper) == "Circuits: mock exam"
    # Renamed by a person, or not a paper: the name stays.
    assert await ask("My revision", asked, paper) == "My revision"
    assert await ask("New chat", "What is KCL?", "# KCL\n\nCurrents add up.") == "What is KCL?"
    # The same over the API, where the whole turn is saved at once.
    thread = await _conversation(db)
    async with session_scope(db) as s:
        (await s.get(Thread, uuid.UUID(thread))).title = "New chat"
    await _save_turn(db, thread, asked, paper, [], "m")
    assert await _title(db, thread) == "Circuits: mock exam"


async def test_a_conversation_without_practice_has_none(db):
    thread = await _conversation(db, ("user", "hi", None), ("assistant", "Hello.", None))
    assert await last_practice(db, thread) is None
    assert await last_practice(db, "not-a-thread") is None
    assert await last_practice(db, None) is None
    assert await last_practice(None, thread) is None
