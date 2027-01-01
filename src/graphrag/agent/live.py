"""The live answer channel: tokens on their way to a reader while the run goes on.

Bound the same way as the tracer (`graphrag.trace`), the token meter and the
source sink, and for the same reason: the text being written happens several
layers down — inside the ReAct agent, inside the review loop's research node,
inside the reviser — and threading a callback through every one of those
signatures would make each of them know about HTTP. Instead, whoever starts a
run binds a channel, and the places that produce answer text publish to it if
one is there.

**With no channel bound nothing changes.** `AgentSession.arun` and the reviser
check `active_channel()` once and take their existing non-streaming path, so
every caller that does not stream — the CLI, the eval harness, `/compare`, the
pipeline inspector — runs exactly as before.

A channel carries *drafts*, not the answer. The review loop may throw a draft
away (a second research pass, a revision) and the output guard may withhold or
rewrite what was written, so the stream is provisional by construction: a
`draft` event starts a fresh text, `token` events extend it, and whoever reads
the channel must treat the authoritative answer — sent separately, after the
guard — as the one that wins.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

# What a draft is, so a reader can label it. `answer` is the agent writing;
# `revision` is the reviser rewriting a draft the checker sent back.
ANSWER = "answer"
REVISION = "revision"


@dataclass(frozen=True)
class LiveEvent:
    """One thing the channel carries.

    kind:
      - ``draft``  a new text starts; `data` names which (ANSWER, REVISION).
                   Whatever was shown before it is superseded.
      - ``token``  `data` extends the current draft.
      - ``tool``   the agent chose a tool; `data` is its name.
      - ``end``    the current draft is complete.
    """

    kind: str
    data: str = ""


class LiveChannel:
    """A queue of `LiveEvent`s from the run to whoever streams it.

    Publishing never blocks and never raises: the run must not be slowed or
    failed by a reader that has gone away. On the loop's own thread — where the
    agent writes — an event is queued immediately, so nothing published before
    the run returns can be missed by a reader that drains right after it. From
    any other thread it goes through `call_soon_threadsafe`, which keeps order.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self._loop = loop or asyncio.get_running_loop()
        self._loop_thread = threading.get_ident()
        self._queue: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self._closed = False

    # -- publishing (the run) --------------------------------------------------

    def _put(self, event: LiveEvent) -> None:
        if self._closed:
            return
        if threading.get_ident() == self._loop_thread:
            self._queue.put_nowait(event)
            return
        try:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, event)
        except RuntimeError:  # the loop is closing; the reader is gone
            self._closed = True

    def draft(self, which: str = ANSWER) -> None:
        self._put(LiveEvent("draft", which))

    def token(self, text: str) -> None:
        if text:
            self._put(LiveEvent("token", text))

    def tool(self, name: str) -> None:
        if name:
            self._put(LiveEvent("tool", name))

    def end(self) -> None:
        self._put(LiveEvent("end"))

    # -- reading (the stream) --------------------------------------------------

    async def get(self, timeout: float) -> LiveEvent | None:
        """The next event, or None if nothing arrives within `timeout`.

        Not `asyncio.wait_for`: until Python 3.12 it loses a cancellation that
        comes together with the event, and the answer could not be stopped."""
        try:
            async with asyncio.timeout(timeout):
                return await self._queue.get()
        except TimeoutError:
            return None

    def drain(self) -> list[LiveEvent]:
        """Everything already queued, without waiting."""
        out: list[LiveEvent] = []
        while True:
            try:
                out.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                return out

    def close(self) -> None:
        self._closed = True


_channel: ContextVar[LiveChannel | None] = ContextVar("graphrag_live_channel", default=None)


def active_channel() -> LiveChannel | None:
    return _channel.get()


@contextmanager
def use_channel(channel: LiveChannel | None) -> Iterator[LiveChannel | None]:
    """Bind `channel` for the run started inside this block. Tasks created in
    the block inherit it, because asyncio copies the context at creation."""
    token = _channel.set(channel)
    try:
        yield channel
    finally:
        _channel.reset(token)


__all__ = [
    "ANSWER",
    "REVISION",
    "LiveChannel",
    "LiveEvent",
    "active_channel",
    "use_channel",
]
