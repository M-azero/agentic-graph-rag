"""Run an ingest with a tracer bound, and keep the trace.

Both ingest paths — the in-process background task and the arq worker — call
`IngestPipeline.run` inside `asyncio.to_thread`, so both get this one wrapper
rather than a copy each. The trace is keyed by the **job id**, which is what
lets the inspector page read an ingest it could never have streamed: the work
may be happening in another process entirely.

Never raises on account of tracing. An ingest that succeeded must not be
reported as failed because a trace could not be written.
"""

from __future__ import annotations

import threading
from typing import Any

from graphrag.core.logging import get_logger
from graphrag.trace import steps as trace_steps
from graphrag.trace.recorder import ERROR, OK, Tracer, use_tracer
from graphrag.trace.store import TraceStore

log = get_logger(__name__)

# How often a running ingest publishes its steps. An ingest's stages take
# seconds (an embedding batch, an extraction call), so this is how late a block
# lights up, not how much work is done.
LIVE_EVERY_SECONDS = 0.5


def run_traced(
    pipeline: Any,
    path: str,
    user_id: str | None,
    shelf: str | None,
    *,
    job_id: str,
    settings: Any,
    trace_store: TraceStore | None,
    title: str | None = None,
) -> Any:
    """`pipeline.run(path, user_id, shelf)`, traced. Blocking — call it off the
    event loop, exactly as the untraced call already is."""
    cfg = getattr(settings, "trace", None)
    if trace_store is None or cfg is None or not cfg.enabled:
        return pipeline.run(path, user_id=user_id, shelf=shelf)

    tracer = Tracer(
        job_id,
        trace_steps.INGEST,
        owner=user_id,
        include_text=cfg.include_text,
        max_steps=cfg.max_steps,
        max_preview_chars=cfg.max_preview_chars,
    )
    stop = _publish_live(tracer, trace_store)
    try:
        with use_tracer(tracer):
            stats = pipeline.run(path, user_id=user_id, shelf=shelf)
    except Exception:
        stop()
        # A failed ingest is exactly when the trace is worth having: it shows
        # which block stopped and what it had at the time.
        tracer.finalize(status=ERROR, title=title or _title(path))
        _persist(tracer, trace_store)
        raise
    stop()
    tracer.finalize(
        status=OK,
        title=title or _title(path),
        documents=stats.documents,
        chunks=stats.chunks,
        entities=stats.entities,
        relations=stats.relations,
        extraction_failures=stats.extraction_failures,
    )
    _persist(tracer, trace_store)
    return stats


def _publish_live(tracer: Tracer, store: TraceStore, every: float = LIVE_EVERY_SECONDS):
    """Snapshot the running trace into the store until the returned function is
    called.

    The ingest may be running in another process (the arq worker), so the API
    cannot drain this tracer the way it drains a query's. Instead the run
    publishes what it has every `every` seconds, and the upload panel's event
    stream reads it back by job id — which is how a document's progress reaches
    the page as it happens rather than all at once when it is done.

    A daemon thread with an Event rather than a timer chain: one thread per
    ingest, woken early on stop, and never able to keep the process alive.
    """
    done = threading.Event()

    def pump() -> None:
        while not done.wait(every):
            try:
                store.save_live(tracer.to_dict())
            except Exception as exc:  # a missed snapshot is only a late one
                log.debug("ingest_live_snapshot_failed", job=tracer.trace_id, error=str(exc))

    thread = threading.Thread(target=pump, name=f"trace-live-{tracer.trace_id}", daemon=True)
    thread.start()

    def stop() -> None:
        done.set()
        thread.join(timeout=every * 2)

    return stop


def _title(path: str) -> str:
    """Fallback for a caller with no display name — the server-side path ingest,
    where the on-disk name *is* the name the operator asked for."""
    return str(path).replace("\\", "/").rsplit("/", 1)[-1] or str(path)


def _persist(tracer: Tracer, store: TraceStore) -> None:
    try:
        store.save(tracer.to_dict())
    except Exception as exc:  # a lost trace must never fail a good ingest
        log.warning("ingest_trace_save_failed", job=tracer.trace_id, error=str(exc))


__all__ = ["run_traced"]
