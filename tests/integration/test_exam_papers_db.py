"""Exam cards against a real database: read after ingest on exam shelves only,
listed per shelf, and gone with their file."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import delete, func, select

from graphrag.db.engine import session_scope
from graphrag.db.models import ExamPaper, File, Shelf, User
from graphrag.exams.store import load_cards, read_file, read_shelf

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
