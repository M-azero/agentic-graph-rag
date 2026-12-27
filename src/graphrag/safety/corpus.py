"""What a shelf is about, in the shape the guard's `corpus` field takes.

The guard judges every question against its policy's app description, and the
deployment's policy says "A general-purpose AI assistant". So a student asking
what their own security course says about ransomware was judged exactly like a
stranger asking how to write ransomware: same words, no context, same verdict.
Telling the judge what the user actually uploaded is what lets it tell study
from intent.

Three sources, all of them already paid for:

- the shelf's **name**, which the user typed;
- the **document names** on it — one indexed Postgres query;
- the **opening sentence of its largest community summaries**, which the
  ingest LLM wrote when it built the graph — one Neo4j read.

Everything here comes from user uploads, so the guard treats it as data: it is
fenced in the judge prompt like the inspected text and can only add context —
it never lowers a threshold or skips a check (`CorpusInfo` in the guard).

Profiles are cached per corpus for a minute. The guard runs on every question,
a shelf's contents change only when an ingest finishes, and a minute-old
description is not a safety problem — a missing one is the thing being fixed.

Nothing here raises: a profile is context for the judge, and failing to build
one must leave the guard exactly as it was before, not fail the question.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from sqlalchemy import select

from graphrag.core.logging import get_logger
from graphrag.db.engine import session_scope
from graphrag.db.models import File

log = get_logger(__name__)

_TTL_SECONDS = 60.0
_MAX_ENTRIES = 512
_MAX_DOCUMENTS = 12
_MAX_TOPICS = 5
_TOPIC_CHARS = 160

_cache: OrderedDict[str, tuple[float, dict[str, Any] | None]] = OrderedDict()
_lock = threading.Lock()


def _first_sentence(text: str, limit: int = _TOPIC_CHARS) -> str:
    """The opening sentence of a summary, on one line and capped."""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    end = re.search(r"(?<=[.!?])\s", flat)
    sentence = flat[: end.start()] if end else flat
    return sentence if len(sentence) <= limit else sentence[: limit - 1] + "…"


def topics_from(communities: list[dict[str, Any]], limit: int = _MAX_TOPICS) -> list[str]:
    """One line per community, largest first (`communities()` sorts by size)."""
    out: list[str] = []
    for row in communities:
        line = _first_sentence(str(row.get("summary") or ""))
        if line and line not in out:
            out.append(line)
        if len(out) >= limit:
            break
    return out


def _owner(user) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(user.user_id))
    except (ValueError, AttributeError, TypeError):
        return None


async def _document_names(db, user, shelf) -> list[str]:
    owner = _owner(user)
    if db is None or owner is None:
        return []
    where = File.user_id == owner
    if shelf.is_default:
        # NULL *is* the default shelf (files predating shelves, a deleted
        # shelf's leftovers); a default shelf with a row may also stamp its id.
        on_shelf = File.shelf_id.is_(None)
        if shelf.id is not None:
            on_shelf = on_shelf | (File.shelf_id == shelf.id)
    else:
        on_shelf = File.shelf_id == shelf.id
    stmt = (
        select(File.name)
        .where(where, on_shelf, File.status != "error")
        .order_by(File.created_at.desc())
        .limit(_MAX_DOCUMENTS)
    )
    async with session_scope(db) as s:
        return [str(n) for n in (await s.execute(stmt)).scalars().all() if n]


def _topics(container, tenant_id: str, slug: str) -> list[str]:
    tenant = container.tenant(tenant_id, slug)
    return topics_from(tenant.graph_store.communities())


async def shelf_profile(container, db, user, shelf) -> dict[str, Any] | None:
    """`{name, documents, topics}` for the guard, or None when there is nothing
    to say (a fresh, empty default shelf)."""
    from graphrag.container import corpus_for

    key = corpus_for(user.tenant_id, shelf.slug)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            _cache.move_to_end(key)
            return hit[1]

    documents: list[str] = []
    topics: list[str] = []
    try:
        documents = await _document_names(db, user, shelf)
    except Exception as exc:
        log.warning("corpus_profile_documents_failed", error=str(exc))
    try:
        topics = await asyncio.to_thread(_topics, container, user.tenant_id, shelf.slug)
    except Exception as exc:
        log.warning("corpus_profile_topics_failed", error=str(exc))

    name = shelf.name if (documents or topics or not shelf.is_default) else ""
    profile = (
        {"name": name, "documents": documents, "topics": topics}
        if (name or documents or topics)
        else None
    )
    with _lock:
        _cache[key] = (now + _TTL_SECONDS, profile)
        _cache.move_to_end(key)
        while len(_cache) > _MAX_ENTRIES:
            _cache.popitem(last=False)
    return profile


def forget(corpus: str | None = None) -> None:
    """Drop one cached profile (or all) — after an ingest or a deletion this
    process handled itself, so the next question sees the new contents."""
    with _lock:
        if corpus is None:
            _cache.clear()
        else:
            _cache.pop(corpus, None)


__all__ = ["forget", "shelf_profile", "topics_from"]
