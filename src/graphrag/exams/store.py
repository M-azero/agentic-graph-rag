"""Exam cards in the database: read a paper once, keep its card, list a shelf's.

A paper is read after it is ingested, from the text the shelf already holds
(no second OCR pass), and only on an exam shelf: one whose preset is "exam" or
whose name says so ("Exams", "Past papers", "Midterm", "امتحانات"). Papers
added before a shelf became one are read on request (`read_shelf`).

Cards go with their file: deleting the document, the shelf's files or the
account deletes them (ON DELETE CASCADE).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select

from graphrag.core.logging import get_logger
from graphrag.core.types import RetrievedChunk
from graphrag.db.engine import session_scope
from graphrag.db.models import ExamPaper, File, Message, Shelf
from graphrag.exams.extract import read_paper
from graphrag.exams.layout import is_practice, named_in, title
from graphrag.exams.request import Practice

log = get_logger(__name__)

_EXAM_NAME = re.compile(
    r"\b(?:exams?|midterms?|finals?|past[\s_-]*papers?|quiz(?:zes)?|test[\s_-]*banks?)\b"
    r"|امتحان|امتحانات|اختبار|اختبارات|نماذج",
    re.IGNORECASE,
)

# How many sets of practice questions back a message can name one.
_SETS = 8

# Papers read at once when a whole shelf is read: a handful of model calls in
# flight, not one per file of a large shelf at the same moment.
_CONCURRENCY = 3


def looks_like_exams(name: str | None) -> bool:
    return bool(_EXAM_NAME.search(name or ""))


def is_exam_shelf(preset: str | None, name: str | None) -> bool:
    return preset == "exam" or looks_like_exams(name)


def _card_dict(row: ExamPaper, file_name: str, path: str = "") -> dict:
    return {
        "file": file_name,
        # What its passages are filed under, so a search result can be told
        # apart: from a past paper, or from the course material.
        "path": path,
        "course": row.course,
        "lecturer": row.lecturer,
        "year": row.year,
        "term": row.term,
        "kind": row.kind,
        "total_marks": row.total_marks,
        "duration": row.duration,
        "questions": list(row.questions or []),
    }


def question_count(card: dict) -> int:
    """How many questions a past paper has, 1a and 1b counted once."""
    asked = card.get("questions") or []
    numbers = [re.match(r"\D*(\d+)", str(q.get("number") or "")) for q in asked]
    return len({m.group(1) for m in numbers if m}) or len(asked)


async def last_practice(db, thread_id: str | None, asked: str = "") -> Practice | None:
    """The practice questions a message is about: those it names, or else the
    last ones of its conversation. `thread_id` must already be known to be the
    caller's. None when there are none, or they cannot be read."""
    if db is None or not thread_id:
        return None
    try:
        async with session_scope(db) as s:
            rows = (
                await s.execute(
                    select(Message.id, Message.content)
                    .where(
                        Message.thread_id == uuid.UUID(thread_id),
                        Message.role == "assistant",
                        Message.content.contains("> **Answer:**", autoescape=True),
                    )
                    .order_by(Message.id.desc())
                    .limit(_SETS)
                )
            ).all()
            sets = [(ident, content) for ident, content in rows if is_practice(content)]
            if not sets:
                return None
            ident, text = sets[named_in(asked, [content for _, content in sets])]
            sources = (
                await s.execute(select(Message.sources).where(Message.id == ident))
            ).scalar_one_or_none()
    except Exception as exc:
        log.warning("practice_unavailable", error=str(exc)[:200])
        return None
    return Practice(
        text,
        sources=tuple(
            RetrievedChunk(
                chunk_id=str(s.get("chunk_id") or ""), text=str(s.get("snippet") or ""),
                source=str(s.get("source") or ""), score=float(s.get("score") or 0),
                retriever=str(s.get("retriever") or "vector"),
            )
            for s in sources or [] if isinstance(s, dict) and s.get("source")
        ),
        titles=tuple(t for _, content in sets if (t := title(content))),
    )


def _on_shelf(ids: list[uuid.UUID], include_null: bool):
    """Files on a shelf. The default shelf's files may carry its row id or, if
    they predate the row, NULL."""
    from sqlalchemy import false, or_

    clauses = []
    if ids:
        clauses.append(File.shelf_id.in_(ids))
    if include_null:
        clauses.append(File.shelf_id.is_(None))
    return or_(*clauses) if clauses else false()  # no such shelf: nothing


async def _shelf_scope(s, owner: uuid.UUID, slug: str | None):
    slug = slug or ""
    rows = (
        await s.execute(
            select(Shelf.id, Shelf.is_default).where(Shelf.user_id == owner, Shelf.slug == slug)
        )
    ).all()
    ids = [row[0] for row in rows]
    return ids, slug == "" or any(row[1] for row in rows)


async def load_cards(db, owner: uuid.UUID | None, slug: str | None) -> list[dict]:
    """Every exam card on one shelf (by slug; "" is the default shelf), oldest
    paper first. [] when there are none."""
    if db is None or owner is None:
        return []
    async with session_scope(db) as s:
        ids, include_null = await _shelf_scope(s, owner, slug)
        rows = (
            await s.execute(
                select(ExamPaper, File.name, File.path)
                .join(File, File.id == ExamPaper.file_id)
                .where(ExamPaper.user_id == owner, ExamPaper.is_exam.is_(True))
                .where(_on_shelf(ids, include_null))
                .order_by(ExamPaper.year, File.name)
            )
        ).all()
    return [_card_dict(row, name, path) for row, name, path in rows]


async def _file_and_shelf(db, file_id: str):
    async with session_scope(db) as s:
        row = (
            await s.execute(
                select(File, Shelf)
                .outerjoin(Shelf, Shelf.id == File.shelf_id)
                .where(File.id == file_id)
            )
        ).first()
    return (row[0], row[1]) if row else (None, None)


async def _default_shelf(db, owner: uuid.UUID) -> Shelf | None:
    async with session_scope(db) as s:
        return (
            await s.execute(
                select(Shelf).where(Shelf.user_id == owner, Shelf.is_default.is_(True))
            )
        ).scalar_one_or_none()


async def read_file(container, db, file_id: str, *, force: bool = False) -> dict | None:
    """Read one ingested file into a card if its shelf is an exam shelf.

    Best-effort and quiet: returns the card, or None when the file is not on
    an exam shelf, is not an exam paper, or could not be read.
    """
    if db is None or not file_id:
        return None
    try:
        file, shelf = await _file_and_shelf(db, file_id)
        if file is None or file.status != "ingested":
            return None
        if shelf is None:  # the default shelf: its row may hold the preset
            shelf = await _default_shelf(db, file.user_id)
        if not force and not is_exam_shelf(
            getattr(shelf, "preset", None), getattr(shelf, "name", None)
        ):
            return None
        tenant_id = await _tenant_of(db, file.user_id)
        if tenant_id is None:
            return None
        slug = getattr(shelf, "slug", "") or ""
        tenant = container.tenant(tenant_id, slug or None)
        text = await asyncio.to_thread(tenant.graph_store.document_text, file.path)
        card = await read_paper(container.extractor_llm, text, file.name)
        await _save(db, file, card)
        log.info("exam_paper_read", file=file_id, exam=card is not None,
                 questions=len(card["questions"]) if card else 0)
        return card
    except Exception as exc:
        log.warning("exam_paper_read_failed", file=file_id, error=str(exc)[:200])
        return None


async def _tenant_of(db, owner: uuid.UUID) -> str | None:
    from graphrag.db.models import User

    async with session_scope(db) as s:
        user = await s.get(User, owner)
        return user.tenant_id if user is not None else None


async def _save(db, file: File, card: dict | None) -> None:
    """Replace the file's card. A file that is not an exam paper keeps a row
    with `is_exam` false, so it is not read again on every request."""
    async with session_scope(db) as s:
        await s.execute(delete(ExamPaper).where(ExamPaper.file_id == file.id))
        s.add(ExamPaper(
            file_id=file.id,
            user_id=file.user_id,
            is_exam=card is not None,
            course=(card or {}).get("course") or "",
            lecturer=(card or {}).get("lecturer") or "",
            year=(card or {}).get("year") or "",
            term=(card or {}).get("term") or "",
            kind=(card or {}).get("kind") or "",
            total_marks=(card or {}).get("total_marks"),
            duration=(card or {}).get("duration") or "",
            questions=(card or {}).get("questions") or [],
            read_at=datetime.now(UTC),
        ))


async def read_shelf(container, db, owner: uuid.UUID, slug: str | None,
                     *, again: bool = False) -> int:
    """Read every ingested file on a shelf that has no card yet (or all of them,
    with `again`). Returns how many were read as exam papers."""
    async with session_scope(db) as s:
        ids, include_null = await _shelf_scope(s, owner, slug)
        query = select(File.id).where(File.user_id == owner, File.status == "ingested")
        query = query.where(_on_shelf(ids, include_null))
        if not again:
            query = query.where(~File.id.in_(select(ExamPaper.file_id)))
        ids = list((await s.execute(query)).scalars().all())
    gate = asyncio.Semaphore(_CONCURRENCY)

    async def one(file_id: str) -> bool:
        async with gate:
            return await read_file(container, db, file_id, force=True) is not None

    results = await asyncio.gather(*(one(i) for i in ids))
    return sum(1 for r in results if r)


__all__ = ["is_exam_shelf", "load_cards", "looks_like_exams", "read_file", "read_shelf"]
