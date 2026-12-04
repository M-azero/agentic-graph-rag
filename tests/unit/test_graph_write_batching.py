"""Graph writes are batched per document, and new uploads skip the orphan sweep.

Two costs that grew with the shelf: three Neo4j round trips per chunk to write
what extraction found, and a scan of every entity in the shelf on every upload
— run even for a document the shelf had never seen, where nothing could have
been orphaned. The Cypher itself is only verifiable against a live Neo4j; these
pin how many queries go out and what they carry.
"""

from __future__ import annotations

from graphrag.config.settings import Settings
from graphrag.core.types import Chunk, Document, Entity, Relation
from graphrag.ingestion.extraction.graph_extractor import Extraction
from graphrag.pipelines.ingest import IngestPipeline
from graphrag.storage.graph.neo4j_store import Neo4jGraphStore

# ── the pipeline ───────────────────────────────────────────────────────────


class _Chunker:
    def chunk(self, document: Document):
        lines = [ln for ln in document.content.splitlines() if ln.strip()]
        return [
            Chunk(doc_id=document.id, index=i, text=ln, source=document.source)
            for i, ln in enumerate(lines)
        ]


class _Embedder:
    def embed_documents(self, texts):
        return [[1.0, 0.0] for _ in texts]


class _Extractor:
    """`fail` fails outright, `none` has no entities, anything else yields an
    entity named after the line plus a shared one, and a relation between them."""

    def extract(self, text: str) -> Extraction:
        if text == "fail":
            return Extraction([], [], failed=True)
        if text == "none":
            return Extraction([], [])
        own, shared = Entity(name=text.title()), Entity(name="Shared")
        return Extraction(
            [own, shared], [Relation(source=own.key, target="shared", type="WITH")]
        )


class _VectorStore:
    def delete_source(self, source):
        return 0

    def upsert(self, chunks):
        pass


class _GraphStore:
    def __init__(self):
        self.calls: list[tuple[str, object]] = []

    def delete_document(self, source):
        return 0

    def link_chunk_sequence(self, chunks):
        pass

    def add_entities(self, entities):
        self.calls.append(("add_entities", list(entities)))

    def add_relations(self, relations):
        self.calls.append(("add_relations", list(relations)))

    def link_chunks_entities(self, links):
        self.calls.append(("link_chunks_entities", list(links)))

    def link_chunk_entities(self, chunk_id, keys):  # the old per-chunk path
        self.calls.append(("link_chunk_entities", (chunk_id, keys)))


class _Container:
    def __init__(self):
        self.settings = Settings()
        self.settings.ingestion.resolve_entities.enabled = False
        self.settings.ingestion.communities.enabled = False
        self.embedder = _Embedder()
        self.chunker = _Chunker()
        self.extractor = _Extractor()
        self.extractor_llm = None
        self.ocr = None
        self.graph_store = _GraphStore()
        self._tenant = type(
            "T", (), {
                "vector_store": _VectorStore(), "graph_store": self.graph_store,
                "user_id": "alice", "corpus": "alice",
            },
        )()

    def tenant(self, user_id=None, shelf=None):
        return self._tenant


def _ingest(tmp_path, lines):
    path = tmp_path / "doc.txt"
    path.write_text("\n".join(lines), encoding="utf-8")
    c = _Container()
    stats = IngestPipeline(c).run(path)
    return c.graph_store.calls, stats


def test_a_document_is_written_in_one_call_per_kind(tmp_path):
    calls, stats = _ingest(tmp_path, ["alpha", "fail", "none", "beta"])

    assert [name for name, _ in calls] == [
        "add_entities", "add_relations", "link_chunks_entities",
    ]
    entities = dict(calls)["add_entities"]
    # Chunk order kept, so last-write-wins on name/type matches the old loop.
    assert [e.name for e in entities] == ["Alpha", "Shared", "Beta", "Shared"]
    links = dict(calls)["link_chunks_entities"]
    assert [keys for _, keys in links] == [["alpha", "shared"], ["beta", "shared"]]
    assert stats.extraction_failures == 1
    assert (stats.entities, stats.relations) == (4, 2)


def test_nothing_extracted_means_nothing_written(tmp_path):
    calls, stats = _ingest(tmp_path, ["none", "fail"])
    assert calls == []
    assert stats.extraction_failures == 1


# ── the Neo4j store ────────────────────────────────────────────────────────


class _Driver:
    """Records every query; `answer` maps a query fragment to its rows."""

    def __init__(self, answer=None):
        self.queries: list[tuple[str, dict]] = []
        self._answer = answer or {}

    def session(self, database=None):
        driver = self

        class _Session:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def run(self, query, **params):
                driver.queries.append((query, params))
                for fragment, rows in driver._answer.items():
                    if fragment in query:
                        return rows
                return []

        return _Session()


def _store(answer=None):
    driver = _Driver(answer)
    return Neo4jGraphStore(driver, "neo4j", "alice"), driver


def test_deleting_a_document_the_shelf_never_had_skips_the_sweep():
    store, driver = _store({"DETACH DELETE c": [{"removed": 0}]})
    assert store.delete_document("new.pdf") == 0
    assert len(driver.queries) == 1


def test_deleting_a_real_document_still_sweeps_orphans_and_summaries():
    store, driver = _store({"DETACH DELETE c": [{"removed": 5}]})
    assert store.delete_document("old.pdf") == 5
    rest = [q for q, _ in driver.queries[1:]]
    assert any("NOT EXISTS" in q and ":Entity" in q for q in rest)
    assert any(":Community" in q for q in rest)


def test_mentions_for_a_whole_document_go_in_one_query():
    store, driver = _store()
    store.link_chunks_entities([("c1", ["a", "b"]), ("c2", ["b"]), ("c3", [])])
    assert len(driver.queries) == 1
    assert driver.queries[0][1]["rows"] == [
        {"chunk_id": "c1", "key": "a"},
        {"chunk_id": "c1", "key": "b"},
        {"chunk_id": "c2", "key": "b"},
    ]


def test_large_writes_are_sliced():
    store, driver = _store()
    store.add_entities([Entity(name=f"e{i}") for i in range(2500)])
    store.link_chunks_entities([(f"c{i}", ["k"]) for i in range(2500)])
    sizes = [len(params["rows"]) for _, params in driver.queries]
    assert sizes == [1000, 1000, 500, 1000, 1000, 500]


def test_an_empty_write_sends_nothing():
    store, driver = _store()
    store.link_chunks_entities([])
    store.add_entities([])
    assert driver.queries == []


def test_community_signature_is_stored_and_defaults_to_none():
    store, driver = _store()
    store.replace_communities([
        {"id": 0, "summary": "s", "entities": [], "size": 3, "embedding": None,
         "signature": "abc"},
        {"id": 1, "summary": "t", "entities": [], "size": 3, "embedding": None},
    ])
    rows = driver.queries[-1][1]["rows"]
    assert [r["signature"] for r in rows] == ["abc", None]
