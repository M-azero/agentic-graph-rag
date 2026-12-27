"""Ingestion pipeline: file -> text -> chunks -> embeddings + knowledge graph.

Documents are written into a single user's isolated namespace. The embedder,
chunker, OCR, and extractor are shared across all users; only the target stores
are user-specific.

    load ── chunk ── embed ── store vectors (user's namespace)
                        └──── extract entities/relations ── store graph ── link chunks
                                        └── resolve duplicate entities
                                        └── rebuild community summaries

Re-ingesting a source is an *update*: its previous chunks are deleted before the
new ones are written, so a shortened document can't leave stale tail chunks
behind (chunk ids are (doc, index)-stable, which without the delete makes old
indexes immortal). The delete waits until the new version is embedded and known
to fit: a provider outage or a full shelf then leaves the old version in place
instead of losing it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from graphrag.container import Container, Tenant
from graphrag.core.logging import get_logger
from graphrag.core.redact import safe_detail
from graphrag.ingestion.chunking.router import route
from graphrag.ingestion.enrich import build_communities, resolve_entities
from graphrag.ingestion.loaders import iter_documents
from graphrag.trace import step
from graphrag.trace import steps as trace_steps

log = get_logger(__name__)


@dataclass
class IngestStats:
    documents: int = 0
    chunks: int = 0
    entities: int = 0
    relations: int = 0
    files: list[str] = field(default_factory=list)
    # Chunks whose extraction call failed outright (provider down, key denied).
    # The vectors for those chunks are stored and searchable; only their graph
    # structure is missing, which is why this is "partial" and not a failure.
    extraction_failures: int = 0

    @property
    def partial(self) -> bool:
        return self.extraction_failures > 0


class LimitExceededError(RuntimeError):
    """The ingest would push the user past a quota. Surfaced as a failed job
    with a message the UI can show, not a stack trace."""


def _traced_documents(documents):
    """Yield each loaded document as its own `ingest.load` step.

    `iter_documents` is a generator, so loading document N+1 happens when this
    loop asks for it — timing it means stepping the generator by hand rather
    than wrapping the `for`.
    """
    while True:
        with step(trace_steps.INGEST_LOAD) as s:
            try:
                document = next(documents)
            except StopIteration:
                s.skip("no more files")
                return
            meta = document.metadata or {}
            s.output(
                source=document.source,
                chars=len(document.content or ""),
                loader=meta.get("loader", ""),
                ocr_pages=meta.get("ocr_pages") or (1 if meta.get("ocr") else 0),
                preview=(document.content or "")[:400],
            )
        yield document


class IngestPipeline:
    def __init__(self, container: Container, max_chunks: int | None = None) -> None:
        self._c = container
        self._max_chunks = max_chunks

    def _chunk(self, document) -> list:
        """Split one document, routing per document when that is enabled.

        The strategy lands in each chunk's metadata: a corpus chunked several
        ways is only debuggable if you can tell which document got which, and
        re-chunking one source means re-ingesting it (the writes below replace
        rather than patch).
        """
        cfg = self._c.settings.chunking
        if not cfg.route_per_document:
            return self._c.chunker.chunk(document)

        chunker, strategy = route(document, self._c.chunkers, cfg.strategy)
        chunks = chunker.chunk(document)
        for chunk in chunks:
            chunk.metadata["chunk_strategy"] = strategy
        if strategy != cfg.strategy:
            log.info("chunk_strategy_routed", source=document.source, strategy=strategy)
        return chunks

    def _check_capacity(self, tenant: Tenant, incoming: int, source: str) -> None:
        """Refuse a document that would exceed the chunk allowance.

        Checked per document rather than once up front: a folder ingest should
        store what fits and stop at the boundary, not fail wholesale.

        `count()` reports this *shelf's* chunks, not the account's, because a
        vector store only ever sees one corpus. The caller closes that gap by
        passing `max_chunks` already reduced by what the user's other shelves
        hold — see `api.routers.ingest._shelf_chunk_budget`.

        Runs before the old version of `source` is deleted, so it subtracts
        what that version holds: a re-ingest is measured against the space it
        is about to free, and a refused one has deleted nothing.
        """
        if not self._max_chunks:
            return
        count = getattr(tenant.vector_store, "count", None)
        if count is None:
            return  # backend can't report a total; the file/storage caps still apply
        held = getattr(tenant.vector_store, "count_source", None)
        current = count()
        freed = held(source) if held is not None else 0
        if current - freed + incoming > self._max_chunks:
            raise LimitExceededError(
                f"Storage limit reached: {current} of {self._max_chunks} chunks used. "
                "Delete a document to free space."
            )

    def run(
        self, path: str | Path, user_id: str | None = None, shelf: str | None = None
    ) -> IngestStats:
        """Ingest into one user's shelf. `shelf` is the slug; empty or None is
        their default shelf, whose corpus is the bare tenant id."""
        c = self._c
        tenant = c.tenant(user_id, shelf)  # resolves + prepares the namespace
        stats = IngestStats()
        extract = c.settings.ingestion.extract_graph
        # Taken before anything is deleted: re-ingesting a document drops the
        # shelf's community summaries, and these are what let the rebuild at
        # the end skip every cluster this document did not change.
        prior_communities = self._prior_communities(tenant) if extract else []

        documents = iter_documents(
            path,
            ocr=c.ocr,
            min_text_chars=c.settings.ocr.min_text_chars,
            ocr_concurrency=c.settings.ocr.max_concurrency,
        )
        for document in _traced_documents(documents):
            if not document.content.strip():
                log.warning("empty_document", source=document.source)
                continue

            with step(trace_steps.INGEST_CHUNK, source=document.source) as s:
                chunks = self._chunk(document)
                s.output(
                    chunks=len(chunks),
                    strategy=(
                        chunks[0].metadata.get("chunk_strategy")
                        if chunks else None
                    ) or c.settings.chunking.strategy,
                    sizes=[len(ch.text) for ch in chunks[:12]],
                    first=chunks[0].text if chunks else "",
                )
            if not chunks:
                continue

            # Everything that can fail for a reason outside this process runs
            # before the previous version is touched: the capacity check, and
            # the embedding call (a provider that is down, rate-limited or out
            # of credit). Deleting first meant a failed re-ingest lost the very
            # document it was updating.
            self._check_capacity(tenant, len(chunks), document.source)

            with step(trace_steps.INGEST_EMBED, chunks=len(chunks)) as s:
                embeddings = c.embedder.embed_documents([ch.text for ch in chunks])
                s.output(
                    vectors=len(embeddings),
                    dim=len(embeddings[0]) if embeddings else 0,
                    model=c.settings.embeddings.model,
                )
            for ch, vec in zip(chunks, embeddings, strict=True):
                ch.embedding = vec

            # Only now replace. What is left after this line is writes to our
            # own stores, not calls to someone else's service.
            replaced = tenant.graph_store.delete_document(document.source)
            replaced += tenant.vector_store.delete_source(document.source)
            if replaced:
                log.info("reingest_replaced", source=document.source, removed=replaced)

            with step(
                trace_steps.INGEST_VECTOR_UPSERT,
                chunks=len(chunks),
                provider=c.settings.storage.vector.provider,
                corpus=tenant.corpus,
            ):
                tenant.vector_store.upsert(chunks)
            with step(
                trace_steps.INGEST_GRAPH_CHUNKS,
                chunks=len(chunks),
                provider=c.settings.storage.vector.provider,
            ) as s:
                if c.settings.storage.vector.provider == "neo4j":
                    s.skip("vectors live in the graph; the store wrote the nodes")
            if c.settings.storage.vector.provider != "neo4j":
                # Vectors live elsewhere, but fulltext search and MENTIONS
                # edges still need the chunk nodes in the graph.
                tenant.graph_store.upsert_chunks(chunks)
            # After both writers, because either one may have authored the
            # nodes: the Neo4j vector store writes them when vectors live in
            # the graph, `upsert_chunks` when they don't. Linking here is what
            # makes the :NEXT chain exist under every vector provider.
            with step(trace_steps.INGEST_LINK_SEQUENCE, chunks=len(chunks)):
                tenant.graph_store.link_chunk_sequence(chunks)

            if extract:
                self._build_graph(tenant, chunks, stats)

            stats.documents += 1
            stats.chunks += len(chunks)
            stats.files.append(document.source)
            log.info(
                "ingested", user=tenant.user_id, corpus=tenant.corpus,
                source=document.source, chunks=len(chunks),
            )

        if extract and stats.documents:
            self._enrich(tenant, prior_communities)
        return stats

    def _prior_communities(self, tenant: Tenant) -> list[dict]:
        """The shelf's current community summaries, or [] when they are off or
        unreadable — reuse is an optimisation, never a reason to fail."""
        if not self._c.settings.ingestion.communities.enabled:
            return []
        try:
            return tenant.graph_store.communities()
        except Exception as exc:
            log.warning("community_snapshot_failed", error=str(exc))
            return []

    def _build_graph(self, tenant: Tenant, chunks, stats: IngestStats) -> None:
        # Extraction is one LLM call per chunk — by far the slowest part of
        # ingest — so those calls run concurrently. Writes stay serial:
        # concurrent MERGEs on the same entity keys only fight for locks.
        workers = max(1, self._c.settings.ingestion.max_concurrency)
        # Timed as one step, not one per chunk: `pool.map` submits under an
        # empty context by design here, so a tracer bound outside does not
        # reach the workers and per-chunk timings would be invented. The
        # per-chunk *results* are recorded below, where they are real.
        with step(
            trace_steps.INGEST_EXTRACT, chunks=len(chunks), concurrency=workers
        ) as s:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                extracted = list(
                    pool.map(self._c.extractor.extract, [c.text for c in chunks])
                )
            s.output(
                failed=sum(1 for r in extracted if r.failed),
                entities=sum(len(r.entities) for r in extracted if not r.failed),
                relations=sum(len(r.relations) for r in extracted if not r.failed),
                sample=[
                    {"name": e.name, "type": e.type}
                    for r in extracted if not r.failed
                    for e in r.entities
                ][:12],
            )

        # One write per kind for the whole document, not three per chunk: each
        # call is a Neo4j round trip with its own session, so a 200-chunk
        # document used to make 600 of them. The order still matters — every
        # entity exists before a relation or a MENTIONS edge looks it up — and
        # the rows keep chunk order, so last-write-wins on `name`/`type` lands
        # exactly as it did when the chunks were written one by one.
        with step(trace_steps.INGEST_GRAPH_WRITE, chunks=len(chunks)) as s:
            written = 0
            entities, relations, mentions = [], [], []
            for chunk, result in zip(chunks, extracted, strict=True):
                if result.failed:
                    stats.extraction_failures += 1
                    continue
                if not result.entities:
                    continue
                entities.extend(result.entities)
                relations.extend(result.relations)
                mentions.append((chunk.id, [e.key for e in result.entities]))
                stats.entities += len(result.entities)
                stats.relations += len(result.relations)
                written += 1
            if entities:
                tenant.graph_store.add_entities(entities)
                if relations:
                    tenant.graph_store.add_relations(relations)
                tenant.graph_store.link_chunks_entities(mentions)
            s.output(
                chunks_written=written,
                entities=stats.entities,
                relations=stats.relations,
                extraction_failures=stats.extraction_failures,
            )

    def _enrich(self, tenant: Tenant, prior_communities: list[dict]) -> None:
        cfg = self._c.settings.ingestion
        with step(
            trace_steps.INGEST_RESOLVE, enabled=cfg.resolve_entities.enabled
        ) as s:
            try:
                merged = resolve_entities(
                    tenant.graph_store, self._c.embedder, cfg.resolve_entities
                )
                s.output(merged=merged)
            except Exception as exc:  # enrichment must never fail the ingest
                log.warning("entity_resolution_failed", error=str(exc))
                # Recorded, not raised: the step reports the degradation
                # without changing that enrichment is best-effort.
                s.meta(failed=True, error=safe_detail(exc))
        with step(
            trace_steps.INGEST_COMMUNITIES, enabled=cfg.communities.enabled
        ) as s:
            try:
                built = build_communities(
                    tenant.graph_store, self._c.embedder, self._c.extractor_llm,
                    cfg.communities,
                    previous=prior_communities,
                    workers=cfg.max_concurrency,
                )
                s.output(
                    communities=built.total,
                    summarized=built.summarized,
                    reused=built.reused,
                )
            except Exception as exc:
                log.warning("community_build_failed", error=str(exc))
                s.meta(failed=True, error=safe_detail(exc))
