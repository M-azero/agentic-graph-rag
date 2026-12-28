"""Deleting really deletes: the assistant's saved memory of a conversation.

A conversation lives in two places: the transcript the user sees, and the
agent's checkpointed memory (every turn, tool call and passage it read). These
cover the second copy: the keys match what the question pipeline writes, a
prefix sweep takes one shelf and nothing else, and throwaway runs (MCP asks,
inspected runs) leave nothing behind.
"""

from __future__ import annotations

import asyncio

from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver

from graphrag.agent.memory import _like, forget, forget_prefixed, memory_key, memory_prefix
from graphrag.container import corpus_for, sanitize_user


def _run(coro):
    return asyncio.run(coro)


async def _seed(saver, *threads: str) -> None:
    for thread in threads:
        config = {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}
        await saver.aput(config, empty_checkpoint(), {}, {})


async def _threads(saver) -> set[str]:
    return {item.config["configurable"]["thread_id"] async for item in saver.alist(None)}


def test_keys_match_what_the_question_pipeline_writes():
    # pipelines/query.py: thread_key = f"{tenant.corpus}:{thread_id}"
    tenant = "alice@example.com"
    assert memory_key(tenant, None, "t1") == f"{corpus_for(sanitize_user(tenant), None)}:t1"
    assert memory_key(tenant, "exams", "t1") == f"{corpus_for(sanitize_user(tenant), 'exams')}:t1"
    assert memory_key(tenant, "exams", "t1").startswith(memory_prefix(tenant, "exams"))


def test_a_shelf_prefix_is_not_a_prefix_of_another_users_shelf():
    # "bob" must not sweep up "bobby": the separator ends every prefix.
    assert not memory_key("bobby", None, "t").startswith(memory_prefix("bob", None))


def test_like_pattern_treats_underscores_literally():
    assert _like("u_1:") == "u\\_1:%"
    assert _like("50%:") == "50\\%:%"
    assert _like("a\\b") == "a\\\\b%"


def test_forget_removes_exact_threads_only():
    async def go():
        saver = InMemorySaver()
        await _seed(saver, "c:one", "c:two", "c:three")
        done = await forget(saver, ["c:one", "c:three", "c:never-existed"])
        return done, await _threads(saver)

    done, left = _run(go())
    assert left == {"c:two"}
    assert done == 3  # a missing key is not a failure: nothing is left of it


def test_forget_prefixed_sweeps_one_shelf_and_spares_the_rest():
    tenant = "alice@example.com"
    mine = memory_prefix(tenant, None)
    exams = memory_prefix(tenant, "exams")
    other = memory_prefix("bob@example.com", None)

    async def go():
        saver = InMemorySaver()
        await _seed(saver, mine + "t1", mine + "mcp-abc", exams + "t2", other + "t3")
        await forget_prefixed(saver, None, [mine, exams])
        return await _threads(saver)

    assert _run(go()) == {other + "t3"}


def test_forgetting_without_a_saver_is_a_no_op():
    assert _run(forget(None, ["x"])) == 0
    assert _run(forget_prefixed(None, None, ["x:"])) == 0
    assert _run(forget_prefixed(InMemorySaver(), None, [])) == 0


def test_a_failing_saver_never_raises():
    class Broken:
        async def adelete_thread(self, key):
            raise RuntimeError("backend down")

        async def alist(self, config):
            raise RuntimeError("backend down")
            yield  # pragma: no cover - makes this an async generator

    assert _run(forget(Broken(), ["a"])) == 0
    assert _run(forget_prefixed(Broken(), None, ["a:"])) == 0


def test_a_sync_only_saver_is_still_cleared():
    class SyncOnly(InMemorySaver):
        async def adelete_thread(self, thread_id):
            raise NotImplementedError

        async def alist(self, config, **kwargs):
            raise NotImplementedError
            yield  # pragma: no cover

    async def go():
        saver = SyncOnly()
        config = {"configurable": {"thread_id": "c:one", "checkpoint_ns": ""}}
        saver.put(config, empty_checkpoint(), {}, {})
        await forget_prefixed(saver, None, ["c:"])
        return list(saver.list(None))

    assert _run(go()) == []
