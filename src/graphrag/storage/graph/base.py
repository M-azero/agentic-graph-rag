"""Graph store interface — the knowledge graph half of the store."""

from __future__ import annotations

import abc

from graphrag.core.types import Chunk, Entity, Relation, RetrievedChunk


class GraphStore(abc.ABC):
    @abc.abstractmethod
    def setup(self) -> None:
        """Create constraints / full-text indexes (idempotent)."""

    @abc.abstractmethod
    def add_entities(self, entities: list[Entity]) -> None: ...

    @abc.abstractmethod
    def add_relations(self, relations: list[Relation]) -> None: ...

    @abc.abstractmethod
    def upsert_chunks(self, chunks: list[Chunk]) -> None:
        """Create/refresh chunk nodes *without* embeddings — needed when the
        vector store is external but fulltext + MENTIONS still live here."""

    @abc.abstractmethod
    def link_chunk_sequence(self, chunks: list[Chunk]) -> None:
        """Record document order: `index` on each node, and a :NEXT edge from
        each chunk to the one that follows it.

        Called from the ingest pipeline rather than from `upsert_chunks`,
        because the chunk nodes have two possible authors — the Neo4j vector
        store writes them when vectors live here, the graph store writes them
        when they don't. Linking separately is the only way the chain exists
        under every vector provider.
        """

    @abc.abstractmethod
    def chunk_window(
        self, chunk_ids: list[str], before: int = 1, after: int = 1
    ) -> list[RetrievedChunk]:
        """The chunks immediately surrounding the given ones, in reading order.

        Walks the :NEXT chain laid down by `link_chunk_sequence`. This is the
        cheap way to recover context a chunk boundary cut in half — one graph
        traversal, no embedding call and no rerank.
        """

    def get_chunks(self, chunk_ids: list[str]) -> list[RetrievedChunk]:
        """The chunks with these ids in this corpus, in the order asked for.

        For reading a passage back by the id a search returned (the MCP
        `fetch` tool). Scoped to the store's corpus like every other read, so
        an id from someone else's documents finds nothing. Not abstract: a
        store that cannot look chunks up by id simply finds none.
        """
        return []

    @abc.abstractmethod
    def link_chunk_entities(self, chunk_id: str, entity_keys: list[str]) -> None: ...

    def link_chunks_entities(self, links: list[tuple[str, list[str]]]) -> None:
        """MENTIONS edges for many chunks at once: `(chunk_id, entity_keys)`
        pairs. Ingest writes a whole document through this. Override it with a
        batched write — this default is one call per chunk."""
        for chunk_id, keys in links:
            self.link_chunk_entities(chunk_id, keys)

    @abc.abstractmethod
    def delete_document(self, source: str) -> int:
        """Drop everything ingested from `source` and return the chunks removed.

        Entities left mentioned by no chunk are removed too — they only exist as
        evidence from some document, so an orphan is dead weight in retrieval.
        Ingest calls this for every document, new ones included, so when nothing
        was removed it should return without touching the rest of the corpus.
        """

    def document_text(self, source: str, max_chars: int = 60_000) -> str:
        """The text ingested from `source`, its chunks in document order.

        Used to read a document again without loading the file (and paying for
        OCR) a second time, e.g. to read a past exam paper into a card. Chunks
        overlap a little at their edges. Stores that cannot do this return "".
        """
        return ""

    @abc.abstractmethod
    def neighbors(self, entity_name: str, hops: int = 2) -> str:
        """Return a human-readable list of relations around an entity."""

    @abc.abstractmethod
    def get_entity(self, name: str) -> dict: ...

    @abc.abstractmethod
    def fulltext_entities(self, query: str, k: int = 5) -> list[str]: ...

    def scored_entities(self, query: str, k: int = 5) -> list[tuple[str, float]]:
        """The entities a query names, with how strongly (best = 1.0), best
        first. A store without match scores weighs every seed the same."""
        return [(name, 1.0) for name in self.fulltext_entities(query, k)]

    @abc.abstractmethod
    def fulltext_chunks(self, query: str, k: int = 8) -> list[RetrievedChunk]: ...

    @abc.abstractmethod
    def chunks_for_entities(
        self, entity_names: list[str], limit: int = 12
    ) -> list[RetrievedChunk]: ...

    @abc.abstractmethod
    def expand_chunks(
        self, entity_names: list[str], hops: int = 2, limit: int = 12,
        weights: list[float] | None = None,
    ) -> list[RetrievedChunk]:
        """Chunks mentioning the seeds or their neighborhood, scored by graph
        distance and by how strongly the query named each seed (`weights`,
        aligned with `entity_names`; equal when None) — the traversal behind
        graph-augmented retrieval."""

    # -- entity resolution ----------------------------------------------------
    @abc.abstractmethod
    def all_entities(self, limit: int = 5000) -> list[dict]: ...

    @abc.abstractmethod
    def merge_entities(self, winner_key: str, loser_keys: list[str]) -> None: ...

    # -- communities (global search) ------------------------------------------
    @abc.abstractmethod
    def entity_edges(self, limit: int = 20000) -> list[tuple[str, str]]: ...

    @abc.abstractmethod
    def replace_communities(self, communities: list[dict]) -> None:
        """Overwrite the corpus's summaries. Rows carry id, summary, entities,
        size, embedding and signature (the hash of the prompt that wrote it)."""

    @abc.abstractmethod
    def communities(self) -> list[dict]:
        """The stored summaries, `signature` included, largest first."""
