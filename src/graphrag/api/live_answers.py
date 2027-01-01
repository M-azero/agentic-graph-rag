"""Answers in flight, each one alive on its own.

An answer used to belong to the connection that asked for it. Opening another
chat, reloading the page or losing the network for a second cancelled the run,
and nothing of it was kept. Here it belongs to its conversation instead: the
run goes to the end whoever is watching, the finished answer is saved, and any
number of readers can follow it from its first word, whenever they arrive. The
page that asked, the same page after a reload, and a phone all see the same
run.

So closing the connection no longer means "stop". Stopping is a request of its
own (`POST /threads/{id}/stop`), and deleting a conversation, a shelf or an
account first stops what is being written in it, so nothing is saved into
something that is going away.

Only a question asked inside a saved conversation is kept going like this. One
with nowhere to save its answer (an API call that names no thread) still ends
when its reader leaves: finishing it would spend tokens on text nobody could
ever read.

The state is this process's own. The API runs one worker (see `--workers 1` in
docker/Dockerfile), so there is no second process to ask. A restart loses what
was in flight; the question stays in its conversation, to be asked again. What
bounds how many one person can have at once is what always did: the message
limit per minute.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from graphrag.api.streaming import LiveFinal, sse_live
from graphrag.core.logging import get_logger
from graphrag.core.redact import safe_detail

log = get_logger(__name__)

# The longest an answer may take. A run stuck on a provider would otherwise
# hold its conversation shut for good, because a conversation answers one
# question at a time.
MAX_SECONDS = 600.0

# How long a finished answer can still be followed. It covers the page that
# read the transcript a moment before the answer was saved and asks to follow
# it a moment after.
KEEP_SECONDS = 60.0

# How long stopping waits for the run to let go of what it holds, and how often
# it asks: a library the run is waiting in may lose the first cancellation.
STOP_SECONDS = 6.0
STOP_TRIES = 3

TOOK_TOO_LONG = (
    "This answer took too long, so it was stopped. Try again, or ask for less at a time."
)


class AlreadyAnswering(Exception):
    """The conversation has an answer in flight."""


class LiveAnswer:
    """One run, and everything it has said so far."""

    def __init__(self, shelf: str = "") -> None:
        self.shelf = shelf
        self._events: list[dict] = []
        self._news = asyncio.Event()
        self._done = False
        self._driver: asyncio.Task | None = None
        self._run: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return not self._done

    def begin(self, run: Callable[[], Awaitable[LiveFinal]], **relay: Any) -> asyncio.Task:
        """Start the run. `relay` is what `sse_live` takes besides it."""
        self._driver = asyncio.create_task(self._drive(run, relay))
        # A callback rather than a `finally` in the task: a task stopped before
        # its first step never enters its body, and its conversation would stay
        # busy for good.
        self._driver.add_done_callback(self._close)
        return self._driver

    async def _drive(self, run: Callable[[], Awaitable[LiveFinal]], relay: dict) -> None:
        """The run's one constant reader: it writes down every event, so the
        people watching can come and go."""

        async def tracked() -> LiveFinal:
            self._run = asyncio.current_task()
            return await run()

        try:
            async with asyncio.timeout(MAX_SECONDS):
                async for event in sse_live(tracked, **relay):
                    self._say(event)
        except TimeoutError:
            log.warning("live_answer_timed_out", seconds=MAX_SECONDS)
            self._end("error", TOOK_TOO_LONG)

    def _close(self, driver: asyncio.Task) -> None:
        if driver.cancelled():
            self._end("stopped", "")
        elif (failure := driver.exception()) is not None:
            # A run's own failure is an `error` event already; this is the
            # relay breaking, and a reader still has to hear of an end.
            log.error("live_answer_relay_failed", error=str(failure))
            self._end("error", safe_detail(failure))
        self._done = True
        self._wake()

    def _end(self, event: str, data: str) -> None:
        self._say({"event": event, "data": data})
        self._say({"event": "done", "data": "[DONE]"})

    def _say(self, event: dict) -> None:
        self._events.append(event)
        self._wake()

    def _wake(self) -> None:
        # Everyone waiting holds the old event; the next wait gets a fresh one.
        news, self._news = self._news, asyncio.Event()
        news.set()

    async def watch(self) -> AsyncIterator[dict]:
        """Everything said so far, then the rest as it happens."""
        at = 0
        while True:
            # Taken before reading, so that what arrives while a reader is
            # being served wakes the wait below instead of being slept through.
            news = self._news
            while at < len(self._events):
                yield self._events[at]
                at += 1
            if self._done:
                return
            await news.wait()

    async def stop(self) -> None:
        """Stop the run, and wait until it has let go. Whoever deletes the
        conversation next must not race a last write into it."""
        for _ in range(STOP_TRIES):
            left = [t for t in (self._driver, self._run) if t is not None and not t.done()]
            if not left:
                return
            left[0].cancel()  # the driver passes it on to the run
            await asyncio.wait(left, timeout=STOP_SECONDS / STOP_TRIES)


class LiveAnswers:
    """Every answer in flight, by who asked and in which conversation."""

    def __init__(self) -> None:
        self._answers: dict[tuple[str, str], LiveAnswer] = {}

    def get(self, owner: str, thread_id: str) -> LiveAnswer | None:
        """The conversation's answer: in flight, or finished a moment ago."""
        return self._answers.get((str(owner), str(thread_id)))

    def answering(self, owner: str) -> set[str]:
        """The conversations of `owner` that are being answered right now."""
        return {
            thread for (who, thread), answer in self._answers.items()
            if who == str(owner) and answer.running
        }

    def is_answering(self, owner: str, thread_id: str) -> bool:
        answer = self.get(owner, thread_id)
        return answer is not None and answer.running

    def start(
        self,
        owner: str,
        thread_id: str,
        run: Callable[[], Awaitable[LiveFinal]],
        *,
        shelf: str = "",
        **relay: Any,
    ) -> LiveAnswer:
        """Start answering in a conversation. Raises `AlreadyAnswering` when it
        is still busy with its last question: two runs in one conversation
        would write over each other's memory of it."""
        if self.is_answering(owner, thread_id):
            raise AlreadyAnswering
        key = (str(owner), str(thread_id))
        answer = LiveAnswer(shelf)
        self._answers[key] = answer
        answer.begin(run, **relay).add_done_callback(lambda _t: self._retire(key, answer))
        return answer

    def _retire(self, key: tuple[str, str], answer: LiveAnswer) -> None:
        def forget() -> None:
            # Unless the conversation has moved on to another answer since.
            if self._answers.get(key) is answer:
                del self._answers[key]

        try:
            asyncio.get_running_loop().call_later(KEEP_SECONDS, forget)
        except RuntimeError:  # the loop is closing, and everything with it
            forget()

    async def stop(self, owner: str, thread_id: str) -> bool:
        """Stop a conversation's answer. False when there was none to stop."""
        answer = self.get(owner, thread_id)
        if answer is None or not answer.running:
            return False
        await answer.stop()
        return True

    async def stop_all(self, owner: str | None = None, shelf: str | None = None) -> int:
        """Stop every answer in flight: all of them, one person's, or the ones
        reading one of their shelves. Returns how many there were."""
        running = [
            answer for (who, _), answer in self._answers.items()
            if answer.running
            and (owner is None or who == str(owner))
            and (shelf is None or answer.shelf == shelf)
        ]
        await asyncio.gather(*(answer.stop() for answer in running))
        return len(running)


__all__ = ["AlreadyAnswering", "LiveAnswer", "LiveAnswers"]
