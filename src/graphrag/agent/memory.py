"""Forgetting conversations: the assistant's saved memory of a chat.

A conversation is stored twice. The transcript the user sees lives in the
app's own tables (`threads`, `messages`). The assistant's working memory of it
(every turn, every tool call and every passage it read) lives in the LangGraph
checkpointer, under the key `{corpus}:{thread}` (see `pipelines/query.py`).
Deleting a chat or an account has to clear both, or "deleted" would mean
"hidden": the second copy carries the same words and more.

Throwaway runs (an MCP `ask`, an inspected run on the pipeline page) get a
thread of their own so they never land in a real conversation. They are
forgotten as soon as they finish, so nothing of them outlives the answer.

Everything here is best-effort and never raises: forgetting is cleanup after
the user-visible action has already succeeded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from graphrag.container import corpus_for, sanitize_user
from graphrag.core.logging import get_logger

log = get_logger(__name__)


def memory_key(tenant_id: str, shelf: str | None, thread_id: str) -> str:
    """The checkpointer key for one thread on one shelf, exactly as the
    question pipeline builds it."""
    return f"{corpus_for(sanitize_user(tenant_id), shelf)}:{thread_id}"


def memory_prefix(tenant_id: str, shelf: str | None) -> str:
    """Every memory key of one shelf starts with this, throwaway runs included."""
    return f"{corpus_for(sanitize_user(tenant_id), shelf)}:"


async def forget(saver, keys: Iterable[str]) -> int:
    """Delete these exact memory threads. Returns how many were attempted
    without error (a key that never existed counts: there is nothing left)."""
    if saver is None:
        return 0
    done = 0
    for key in dict.fromkeys(k for k in keys if k):
        try:
            try:
                await saver.adelete_thread(key)
            except NotImplementedError:  # a sync-only saver (the worker's)
                await asyncio.to_thread(saver.delete_thread, key)
            done += 1
        except Exception as exc:
            log.warning("memory_forget_failed", error=str(exc))
    return done


async def forget_prefixed(saver, db, prefixes: Iterable[str]) -> int:
    """Delete every memory thread whose key starts with one of `prefixes`."""
    wanted = [p for p in dict.fromkeys(prefixes) if p]
    if saver is None or not wanted:
        return 0
    return await forget(saver, await _keys_starting(saver, db, wanted))


def _like(prefix: str) -> str:
    """A LIKE pattern matching `prefix` literally: corpus names hold `_`,
    which LIKE would otherwise read as "any one character"."""
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


async def _keys_starting(saver, db, prefixes: list[str]) -> list[str]:
    found: set[str] = set()
    if type(saver).__name__ in {"AsyncPostgresSaver", "PostgresSaver"} and db is not None:
        # The saver writes into the app's own database; its `checkpoints`
        # table is indexed on thread_id, and a prefix LIKE can use it.
        from sqlalchemy import text

        from graphrag.db.engine import session_scope

        try:
            async with session_scope(db) as s:
                for prefix in prefixes:
                    rows = await s.execute(
                        text(
                            "SELECT DISTINCT thread_id FROM checkpoints "
                            "WHERE thread_id LIKE :pattern ESCAPE '\\'"
                        ),
                        {"pattern": _like(prefix)},
                    )
                    found.update(str(row[0]) for row in rows)
            return sorted(found)
        except Exception as exc:
            log.warning("memory_list_failed", error=str(exc))
            return []
    # Anything else (in memory, Redis): walk what it holds. Small stores only,
    # which is what these backends are used for.
    def keep(item) -> None:
        thread = str((item.config or {}).get("configurable", {}).get("thread_id", ""))
        if any(thread.startswith(p) for p in prefixes):
            found.add(thread)

    try:
        try:
            async for item in saver.alist(None):
                keep(item)
        except NotImplementedError:  # a sync-only saver
            for item in await asyncio.to_thread(lambda: list(saver.list(None))):
                keep(item)
    except Exception as exc:
        log.warning("memory_list_failed", error=str(exc))
    return sorted(found)


__all__ = ["forget", "forget_prefixed", "memory_key", "memory_prefix"]
