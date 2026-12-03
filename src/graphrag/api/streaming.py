"""Server-Sent Events for a live answer: the steps, the words, then the verdict.

The whole run — input guard, relevance gate, the agent (or the review loop),
citation check, output guard, billing — executes as one task, exactly as the
non-streaming path does. While it runs, this module relays two things to the
reader:

* **steps**, from the per-run tracer, so the page can light each stage up as
  the request passes through it;
* **drafts**, from the live channel (`graphrag.agent.live`), so the answer is
  read as it is written.

Then, once the output guard has ruled, one ``final`` event carries the answer
that actually stands. That is what makes streaming compatible with enforcement:
the guard still sees the whole answer before anything is *kept*. A blocked
answer is retracted on the reader's screen and a redacted one is rewritten in
place; the transcript only ever stores the final text. What streaming gives up
is that the reader may glimpse a draft the guard later withdraws, which is why
anything shaped like a credential or an e-mail address is masked before it
leaves the process (`StreamMasker`) — the guard's own redaction then has the
last word.

Events, in order:

    step      a pipeline stage started or changed (whole step, not a delta)
    tool      the agent chose a retrieval tool (name)
    draft     a new draft starts — `{"kind": "answer" | "revision"}`;
              whatever text was shown before is superseded
    token     text appended to the current draft (raw text)
    replace   the current draft's whole text, when masking had to rewrite
              something already sent
    sources   the cited sources (JSON list) — kept for API callers
    safety    the guard's verdict, when it did anything (JSON)
    final     the authoritative answer (JSON) — always wins over the drafts
    error     a scrubbed message, if the run failed
    done      always last
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from graphrag.agent.live import LiveChannel, LiveEvent, use_channel
from graphrag.core.logging import get_logger
from graphrag.core.redact import redact_secrets, safe_detail
from graphrag.trace import Tracer, use_tracer

log = get_logger(__name__)

# How long the relay waits for a token before checking the tracer for steps.
# Steps change on I/O boundaries seconds apart, so this only bounds how late a
# block lights up; tokens are relayed the moment they arrive regardless.
_TICK_SECONDS = 0.1

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
EMAIL_PLACEHOLDER = "[email]"

# A word still being written is held back until it is complete, so a pattern
# that spans several tokens is matched whole before any of it is sent.
_WHITESPACE = re.compile(r"\s")


def mask_in_flight(text: str) -> str:
    """What a reader may see of a draft before the guard has ruled.

    Deliberately narrow: only patterns that are unambiguous on sight. Anything
    subtler (names, phone numbers that look like years, groundedness) is the
    output guard's call, made on the whole answer.
    """
    return redact_secrets(_EMAIL.sub(EMAIL_PLACEHOLDER, text))


class StreamMasker:
    """Turns raw draft tokens into masked `token` / `replace` events.

    Tokens are accumulated and masked as a whole up to the last complete word,
    and only the new part is sent. If masking ever has to change text that was
    already sent — a pattern that only became recognisable later — the whole
    draft goes out once as a `replace`, so the reader never keeps an unmasked
    fragment.
    """

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._raw = ""
        self._sent = ""

    @property
    def raw(self) -> str:
        return self._raw

    def reset(self) -> None:
        self._raw = ""
        self._sent = ""

    def feed(self, text: str) -> list[dict]:
        self._raw += text
        if not self.enabled:
            self._sent += text
            return [{"event": "token", "data": text}]
        last_space = max((m.end() for m in _WHITESPACE.finditer(self._raw)), default=0)
        if last_space == 0:
            return []
        return self._emit(self._raw[:last_space])

    def flush(self) -> list[dict]:
        if not self.enabled:
            return []
        return self._emit(self._raw)

    def _emit(self, upto: str) -> list[dict]:
        masked = mask_in_flight(upto)
        if masked.startswith(self._sent):
            delta = masked[len(self._sent):]
            self._sent = masked
            return [{"event": "token", "data": delta}] if delta else []
        self._sent = masked
        return [{"event": "replace", "data": masked}]


@dataclass
class LiveFinal:
    """What the run settled on — the payload of the `final` event."""

    answer: str
    sources: list[dict] = field(default_factory=list)
    safety: dict | None = None
    # ok | revised | flagged | refused | off_topic | blocked | redacted
    outcome: str = "ok"
    trace_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "sources": self.sources,
            "safety": self.safety,
            "outcome": self.outcome,
            "trace_id": self.trace_id,
        }


def _relay(event: LiveEvent, masker: StreamMasker) -> list[dict]:
    if event.kind == "draft":
        masker.reset()
        return [{"event": "draft", "data": json.dumps({"kind": event.data})}]
    if event.kind == "token":
        return masker.feed(event.data)
    if event.kind == "end":
        return masker.flush()
    if event.kind == "tool":
        return [{"event": "tool", "data": event.data}]
    return []


def _steps(tracer: Tracer | None) -> list[dict]:
    if tracer is None:
        return []
    return [{"event": "step", "data": json.dumps(s.to_dict())} for s in tracer.drain()]


async def sse_live(
    run: Callable[[], Awaitable[LiveFinal]],
    *,
    tracer: Tracer | None = None,
    mask: bool = True,
    on_finish: Callable[[LiveFinal | None, BaseException | None], None] | None = None,
) -> AsyncIterator[dict]:
    """Run `run()` with a live channel (and the tracer, if any) bound, relaying
    everything it produces, then the final answer.

    `on_finish` is told how the run ended — the caller uses it to persist the
    trace — and is never allowed to break the stream.
    """
    channel = LiveChannel()
    masker = StreamMasker(enabled=mask)

    # Bound around task creation: asyncio copies the context into the task, so
    # every layer the run reaches sees the same channel and tracer.
    with use_tracer(tracer), use_channel(channel):
        task = asyncio.create_task(run())

    final: LiveFinal | None = None
    failure: BaseException | None = None
    aborted = False
    try:
        while not task.done():
            event = await channel.get(_TICK_SECONDS)
            pending = ([event] if event is not None else []) + channel.drain()
            for item in pending:
                for out in _relay(item, masker):
                    yield out
            for out in _steps(tracer):
                yield out

        # Whatever landed between the last tick and the task finishing. One
        # turn of the loop first, so events a worker thread handed over with
        # `call_soon_threadsafe` have been delivered.
        await asyncio.sleep(0)
        for item in channel.drain():
            for out in _relay(item, masker):
                yield out
        for out in _steps(tracer):
            yield out

        final = await task
    except (asyncio.CancelledError, GeneratorExit):
        # The reader went away — the server cancels us at an await, or closes
        # the generator at a yield. Either way, stop the work rather than let an
        # abandoned question keep spending.
        aborted = True
        task.cancel()
        raise
    except Exception as exc:
        failure = exc
        # Scrubbed: this reaches the browser verbatim, and a provider SDK's
        # message can carry the request URL with the key in it. The unredacted
        # text stays in the server log.
        log.exception("live_answer_failed", error=str(exc), kind=type(exc).__name__)
        for out in _steps(tracer):
            yield out
        yield {"event": "error", "data": safe_detail(exc)}
    finally:
        channel.close()
        if on_finish is not None and not aborted:
            try:
                on_finish(final, failure)
            except Exception as exc:  # bookkeeping must not break the answer
                log.warning("live_finish_hook_failed", error=str(exc))

    if final is not None:
        yield {"event": "sources", "data": json.dumps(final.sources)}
        if final.safety:
            yield {"event": "safety", "data": json.dumps(final.safety)}
        yield {"event": "final", "data": json.dumps(final.to_dict())}
    yield {"event": "done", "data": "[DONE]"}


__all__ = [
    "EMAIL_PLACEHOLDER",
    "LiveFinal",
    "StreamMasker",
    "mask_in_flight",
    "sse_live",
]
