"""Conversations, stored server-side.

Chat history used to live in the browser's localStorage, which meant it was
lost on a cache clear and invisible from another device — while the agent's own
memory sat on the server under a matching id. These endpoints make the
transcript the server's too, so the two halves of a conversation stop drifting
apart.

A thread id is a UUID that belongs to a user. Every read and write checks
ownership, so an id guessed or copied from elsewhere reaches nothing.

An answer being written belongs to its conversation, not to the page that asked
(`api/live_answers.py`): the list and the transcript say which conversations
are being answered, and two routes here follow such an answer and stop it.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sse_starlette.sse import EventSourceResponse

from graphrag.api.deps import AuthUser, get_container, get_current_user, get_db
from graphrag.api.schemas import (
    Acknowledged,
    MessageInfo,
    ThreadCreate,
    ThreadInfo,
    ThreadList,
    ThreadMessages,
    ThreadUpdate,
)
from graphrag.db.engine import session_scope
from graphrag.db.models import Message, Shelf, Thread
from graphrag.limits import LimitService, get_limits, reject_with
from graphrag.limits.service import LimitBreach
from graphrag.shelves import shelf_for_request

router = APIRouter(prefix="/threads", tags=["threads"])


def _require_db(db):
    if db is None:
        raise HTTPException(
            status_code=503, detail="Chat history needs a database. Set GRAPHRAG_DATABASE_URL."
        )
    return db


def _user_uuid(user: AuthUser) -> uuid.UUID:
    try:
        return uuid.UUID(str(user.user_id))
    except (ValueError, AttributeError, TypeError):
        # Dev-mode identities aren't account rows, so there is nothing to own.
        raise HTTPException(
            status_code=400, detail="Server-side threads require a real account."
        ) from None


def _shape(thread: Thread, answering: bool = False) -> ThreadInfo:
    return ThreadInfo(
        id=str(thread.id),
        title=thread.title,
        created_at=thread.created_at.isoformat() if thread.created_at else "",
        updated_at=thread.updated_at.isoformat() if thread.updated_at else "",
        shelf_id=str(thread.shelf_id) if thread.shelf_id else None,
        answering=answering,
    )


async def _owned(s, thread_id: str, owner: uuid.UUID) -> Thread:
    try:
        tid = uuid.UUID(thread_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="No such conversation.") from None
    thread = (
        await s.execute(
            select(Thread).where(
                Thread.id == tid, Thread.user_id == owner, Thread.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if thread is None:
        # 404 rather than 403: a thread the caller doesn't own should be
        # indistinguishable from one that was never there.
        raise HTTPException(status_code=404, detail="No such conversation.")
    return thread


@router.get("", response_model=ThreadList)
async def list_threads(
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
) -> ThreadList:
    async with session_scope(_require_db(db)) as s:
        rows = (
            await s.execute(
                select(Thread)
                .where(Thread.user_id == _user_uuid(user), Thread.deleted_at.is_(None))
                .order_by(Thread.updated_at.desc())
                .limit(200)
            )
        ).scalars().all()
        answering = request.app.state.live_answers.answering(user.user_id)
        return ThreadList(threads=[_shape(t, str(t.id) in answering) for t in rows])


@router.post("", response_model=ThreadInfo)
async def create_thread(
    payload: ThreadCreate,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
    limits: LimitService = Depends(get_limits),
) -> ThreadInfo:
    owner = _user_uuid(user)
    effective = await limits.effective(user.user_id)
    # Resolved (and ownership-checked) before the transaction: `resolve` opens
    # its own session, and nesting one inside this one would deadlock on the
    # same connection.
    shelf = await shelf_for_request(db, user, payload.shelf_id)
    async with session_scope(_require_db(db)) as s:
        live = (
            await s.execute(
                select(func.count())
                .select_from(Thread)
                .where(Thread.user_id == owner, Thread.deleted_at.is_(None))
            )
        ).scalar_one()
        if live >= effective.max_threads:
            raise reject_with(
                LimitBreach("max_threads", int(live), effective.max_threads)
            )

        thread = Thread(
            user_id=owner,
            title=(payload.title or "New chat")[:120],
            # Pinned here and never changed. The agent's memory for this thread
            # is keyed on the shelf's corpus, so a conversation that moved
            # shelves would lose its history and start citing passages its own
            # transcript never mentioned.
            shelf_id=shelf.id,
        )
        s.add(thread)
        await s.flush()
        return _shape(thread)


@router.patch("/{thread_id}", response_model=ThreadInfo)
async def rename_thread(
    thread_id: str,
    payload: ThreadUpdate,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
) -> ThreadInfo:
    async with session_scope(_require_db(db)) as s:
        thread = await _owned(s, thread_id, _user_uuid(user))
        if payload.title is not None:
            thread.title = payload.title[:120] or "New chat"
        return _shape(thread)


@router.delete("/{thread_id}", response_model=Acknowledged)
async def delete_thread(
    thread_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
    container=Depends(get_container),
) -> Acknowledged:
    """Delete a conversation for good: the transcript (its messages go with
    the thread row) and the assistant's memory of it.

    It used to be a soft delete that kept every message, which made "delete"
    mean "hide". Nothing reads a deleted thread, and the message allowance is
    a counter of its own, so deleting cannot hand back spent messages."""
    owner = _user_uuid(user)
    async with session_scope(_require_db(db)) as s:
        found = str((await _owned(s, thread_id, owner)).id)
    # An answer still being written would put its memory of the conversation
    # back after it was deleted, so it is stopped first.
    await request.app.state.live_answers.stop(user.user_id, found)
    async with session_scope(db) as s:
        thread = await _owned(s, found, owner)
        # The memory key is per shelf; a thread asked across several shelves
        # (or one whose shelf has since gone) is covered by trying them all.
        slugs = set(
            (await s.execute(select(Shelf.slug).where(Shelf.user_id == owner))).scalars().all()
        )
        slugs.add("")
        await s.delete(thread)
    await _forget_thread(container, user, slugs, thread_id)
    return Acknowledged(message="Conversation deleted.")


async def _forget_thread(container, user: AuthUser, slugs, thread_id: str) -> None:
    from graphrag.agent.memory import forget, memory_key

    if container is None or not container.settings.agent.memory:
        return
    try:
        saver = container.checkpointer
    except Exception:  # memory backend down: the transcript is gone regardless
        return
    await forget(saver, [memory_key(user.tenant_id, slug, thread_id) for slug in sorted(slugs)])


@router.get("/{thread_id}/live")
async def watch_answer(
    thread_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
) -> EventSourceResponse:
    """Follow the answer being written in a conversation: what it has said so
    far, then the rest as it happens. The events are those of a streamed
    `/query` (`api/streaming.py`), plus `stopped` when somebody stops it."""
    async with session_scope(_require_db(db)) as s:
        found = str((await _owned(s, thread_id, _user_uuid(user))).id)
    answer = request.app.state.live_answers.get(user.user_id, found)
    if answer is None:
        raise HTTPException(
            status_code=404, detail="Nothing is being answered in this conversation."
        )
    return EventSourceResponse(answer.watch())


@router.post("/{thread_id}/stop", response_model=Acknowledged)
async def stop_answer(
    thread_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
) -> Acknowledged:
    """Stop the answer being written in a conversation. Its question stays;
    no answer is saved. Stopping when nothing is running is not an error: the
    answer may have finished while the request was on its way."""
    async with session_scope(_require_db(db)) as s:
        found = str((await _owned(s, thread_id, _user_uuid(user))).id)
    stopped = await request.app.state.live_answers.stop(user.user_id, found)
    return Acknowledged(message="Stopped." if stopped else "Nothing was being answered.")


@router.get("/{thread_id}/messages", response_model=ThreadMessages)
async def thread_messages(
    thread_id: str,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    db=Depends(get_db),
) -> ThreadMessages:
    live = request.app.state.live_answers
    async with session_scope(_require_db(db)) as s:
        thread = await _owned(s, thread_id, _user_uuid(user))
        # Asked before the transcript is read: an answer that finishes in
        # between is then in the rows, or can still be followed, never neither.
        answering = live.is_answering(user.user_id, str(thread.id))
        rows = (
            await s.execute(
                select(Message).where(Message.thread_id == thread.id).order_by(Message.id)
            )
        ).scalars().all()
        return ThreadMessages(
            thread=_shape(thread, answering),
            messages=[
                MessageInfo(
                    id=m.id,
                    role=m.role,
                    content=m.content,
                    sources=m.sources or [],
                    model=m.model or "",
                    created_at=m.created_at.isoformat() if m.created_at else "",
                )
                for m in rows
            ],
        )
