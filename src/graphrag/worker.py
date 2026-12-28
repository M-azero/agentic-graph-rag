"""Arq worker: runs ingestion off the API process so a big upload never blocks a
request, and so the heavy work runs in a container you can resource-limit
separately.

Run it:  arq graphrag.worker.WorkerSettings
"""

from __future__ import annotations

import asyncio
import os

from arq.connections import RedisSettings

from graphrag.config.settings import Secrets
from graphrag.container import Container
from graphrag.core.logging import get_logger
from graphrag.core.redact import safe_detail
from graphrag.ingestion.status import finalize_file
from graphrag.jobs import JobStatus, JobStore
from graphrag.pipelines import IngestPipeline
from graphrag.trace import TraceStore
from graphrag.trace.ingest import run_traced

log = get_logger(__name__)

# Through Secrets, not raw os.environ — so a bare `arq graphrag.worker...` run
# picks the URL up from .env exactly like every other entrypoint.
_REDIS_URL = Secrets().redis_url


async def ingest_task(
    ctx: dict,
    job_id: str,
    path: str,
    user_id: str | None,
    max_chunks: int | None = None,
    file_id: str | None = None,
    shelf: str | None = None,
) -> None:
    container: Container = ctx["container"]
    store: JobStore = ctx["jobs"]
    # `owner` on every write, including the failure path: the status endpoint
    # matches on it, so an unowned job is not merely unprotected — it is
    # invisible to the user who created it.
    store.set(JobStatus(job_id, status="running", owner=user_id))
    try:
        # The pipeline is blocking (embeddings, Neo4j) — run it off the event loop.
        # `max_chunks` is the caller's quota: without it an off-process ingest
        # was the one path that could write past the chunk ceiling. `shelf`
        # names the corpus; dropping it would file every worker-run ingest on
        # the user's default shelf regardless of where they uploaded it.
        # Traced under the job id, which is how a worker-run ingest reaches
        # the inspector page: the API process was never in the loop, so the
        # steps have to travel through the shared store.
        stats = await asyncio.to_thread(
            run_traced,
            IngestPipeline(container, max_chunks=max_chunks),
            path, user_id, shelf,
            job_id=job_id,
            settings=container.settings,
            trace_store=ctx.get("traces"),
        )
        store.set(
            JobStatus(
                job_id,
                status="partial" if stats.partial else "done",
                documents=stats.documents, chunks=stats.chunks,
                entities=stats.entities, relations=stats.relations, owner=user_id,
            )
        )
    except Exception as exc:  # record failure; don't crash the worker
        log.warning("ingest_task_failed", job=job_id, error=str(exc))
        store.set(
            JobStatus(job_id, status="error", detail=safe_detail(exc), owner=user_id)
        )
    # Same stamp the in-process path applies. Without it a document ingested
    # off-process stays "uploaded" forever and the UI never shows it as ready.
    await finalize_file(ctx.get("db"), file_id, store.get(job_id))
    # On an exam shelf, read the paper into its card (graphrag/exams).
    from graphrag.exams.store import read_file

    await read_file(container, ctx.get("db"), file_id)


async def startup(ctx: dict) -> None:
    # Build the container once per worker so models load a single time.
    container = Container()
    provider = container.settings.storage.vector.provider
    if provider == "duckdb":
        # DuckDB takes an exclusive file lock, so the API and this worker cannot
        # both hold a tenant's database. Refuse at startup rather than fail
        # every ingest with a confusing IO error at write time.
        raise RuntimeError(
            "The duckdb vector provider requires single-process ownership, so it "
            "cannot run with a separate ingest worker. Either unset "
            "GRAPHRAG_USE_WORKER (ingest runs inside the API), or switch "
            "storage.vector.provider to neo4j."
        )
    ctx["container"] = container
    ctx["jobs"] = JobStore(container.redis)
    # Shares Redis with the API, which is the whole point: an ingest traced
    # here has to be readable from the process serving /trace/{job_id}.
    ctx["traces"] = TraceStore(
        container.redis, ttl_seconds=container.settings.trace.ttl_seconds
    )
    # Its own engine: the worker is a separate process, so it cannot share the
    # API's. Optional — without a database there is simply no file row to stamp.
    ctx["db"] = None
    if container.secrets.database_url:
        try:
            from graphrag.db import build_engine, build_sessionmaker

            ctx["engine"] = build_engine(container.secrets.database_url)
            ctx["db"] = build_sessionmaker(ctx["engine"])
        except Exception as exc:
            log.warning("worker_database_unavailable", error=str(exc))
    log.info("worker_started", vector_provider=provider)


async def shutdown(ctx: dict) -> None:
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()


class WorkerSettings:
    functions = [ingest_task]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_REDIS_URL)
    max_jobs = int(os.environ.get("GRAPHRAG_WORKER_CONCURRENCY", "2"))
    keep_result = 3600
    job_timeout = int(os.environ.get("GRAPHRAG_JOB_TIMEOUT", "3600"))
