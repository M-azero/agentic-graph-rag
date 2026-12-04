"""Everything on DeepInfra: the hosted reranker, the embedding switch, and the
migration that rewrites stored vectors when the embedding model changes.

The live calls behind these choices were made by hand (2026-12-04); these pin
the code paths without a network.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from graphrag.config.settings import EmbeddingCfg, RerankCfg, Secrets
from graphrag.core.errors import ProviderError
from graphrag.core.types import Chunk, RetrievedChunk
from graphrag.embeddings.base import embedding_space
from graphrag.retrieval.reranker import (
    CALIBRATED,
    APIReranker,
    LLMReranker,
    _build_one,
)
from graphrag.storage.vector.duckdb_store import (
    DuckDBVectorStore,
    close_all,
    read_space,
)

# ── the hosted reranker ────────────────────────────────────────────────────


def _chunks(n):
    return [
        RetrievedChunk(chunk_id=f"c{i}", text=f"text {i}", source="s", score=0.0,
                       retriever="vector", metadata={})
        for i in range(n)
    ]


class _Client:
    """Stands in for httpx.Client; records the request, returns `scores`."""

    def __init__(self, scores, status=200):
        self._scores = scores
        self._status = status
        self.sent = []

    def post(self, url, json, headers):
        self.sent.append((url, json, headers))

        def raise_for_status():
            if self._status != 200:
                raise RuntimeError(f"HTTP {self._status}")

        return SimpleNamespace(
            raise_for_status=raise_for_status, json=lambda: {"scores": self._scores}
        )


def _reranker(scores, status=200):
    r = APIReranker("deepinfra", "Qwen/Qwen3-Reranker-8B",
                    Secrets(DEEPINFRA_TOKEN="tok"))
    r._client = _Client(scores, status)
    return r


def test_a_deepinfra_reranker_model_goes_to_the_rerank_endpoint():
    cfg = RerankCfg(provider="deepinfra", model="Qwen/Qwen3-Reranker-8B")
    assert isinstance(_build_one(cfg.provider, cfg.model, cfg, Secrets()), APIReranker)


def test_a_deepinfra_chat_model_is_still_a_generative_reranker():
    cfg = RerankCfg(provider="deepinfra", model="deepseek-ai/DeepSeek-V4-Flash")
    built = _build_one(cfg.provider, cfg.model, cfg, Secrets(DEEPINFRA_TOKEN="tok"))
    assert isinstance(built, LLMReranker)


def test_scores_come_back_ranked_trimmed_and_calibrated():
    r = _reranker([0.1, 0.99, 0.0, 0.5])
    ranked = r.rerank("who founded it?", _chunks(4), top_k=2)

    assert [c.chunk_id for c in ranked] == ["c1", "c3"]
    assert [c.score for c in ranked] == [0.99, 0.5]
    # Calibrated: its 0-1 scores are what the relevance gate compares against.
    assert all(c.metadata[CALIBRATED] for c in ranked)

    url, body, headers = r._client.sent[0]
    assert url.endswith("/v1/inference/Qwen/Qwen3-Reranker-8B")
    assert body == {"queries": ["who founded it?"],
                    "documents": ["text 0", "text 1", "text 2", "text 3"]}
    assert headers["Authorization"] == "Bearer tok"


def test_a_short_score_list_is_refused_not_misaligned():
    # Pairing chunk N with chunk N+1's score would rank silently wrong.
    with pytest.raises(ProviderError):
        _reranker([0.9, 0.1]).rerank("q", _chunks(3), top_k=3)


def test_an_http_error_raises_so_the_chain_fails_over():
    with pytest.raises(RuntimeError):
        _reranker([0.5], status=503).rerank("q", _chunks(1), top_k=1)


def test_no_token_is_a_clear_error():
    r = APIReranker("deepinfra", "Qwen/Qwen3-Reranker-8B", Secrets(DEEPINFRA_TOKEN=None))
    with pytest.raises(ProviderError, match="DEEPINFRA_TOKEN"):
        r.rerank("q", _chunks(1), top_k=1)


# ── embeddings ─────────────────────────────────────────────────────────────


def test_api_embedders_apply_the_instruction_prefixes():
    from graphrag.embeddings.api_providers import LangChainEmbedder

    seen = []
    backend = SimpleNamespace(
        embed_documents=lambda texts: seen.append(("docs", texts)) or [[0.0]] * len(texts),
        embed_query=lambda text: seen.append(("query", text)) or [0.0],
    )
    cfg = EmbeddingCfg(provider="deepinfra", model="Qwen/Qwen3-Embedding-8B",
                       query_prefix="Instruct: find it\nQuery:", document_prefix="")
    emb = LangChainEmbedder(backend, cfg)
    emb.embed_query("who?")
    emb.embed_documents(["a passage"])

    assert seen == [("query", "Instruct: find it\nQuery:who?"), ("docs", ["a passage"])]
    assert emb.dim == 4096


def test_the_embedding_space_changes_with_anything_that_moves_vectors():
    base = EmbeddingCfg(model="Qwen/Qwen3-Embedding-8B")
    spaces = {
        embedding_space(base),
        embedding_space(base.model_copy(update={"dimensions": 1024})),
        embedding_space(base.model_copy(update={"query_prefix": "Query:"})),
        embedding_space(base.model_copy(update={"model": "BAAI/bge-m3"})),
    }
    assert len(spaces) == 4
    assert embedding_space(base) == embedding_space(base.model_copy())


def test_the_cache_stores_compact_float32_and_round_trips():
    from graphrag.embeddings.cache import _decode, _encode

    vec = [0.5, -1.25, 3.0, 0.0]
    raw = _encode(vec)
    assert _decode(raw) == vec
    # 4096 dims: ~22 KB instead of ~80 KB of JSON.
    assert len(_encode([0.123456789] * 4096)) < 22_000


def test_an_old_json_cache_entry_reads_as_a_miss():
    from graphrag.embeddings.cache import CachedEmbedder

    class _Redis:
        def mget(self, keys):
            return ["[0.1, 0.2, 0.3]"] * len(keys)  # the pre-switch format

        def pipeline(self):
            return SimpleNamespace(setex=lambda *a: None, execute=lambda: None)

    inner = SimpleNamespace(dim=2, embed_documents=lambda t: [[7.0, 7.0]] * len(t))
    cached = CachedEmbedder(inner, _Redis(), "space", 60)
    assert cached.embed_documents(["x"]) == [[7.0, 7.0]]


def test_global_search_ignores_summaries_from_another_width():
    from graphrag.ingestion.enrich import global_search

    graph = SimpleNamespace(communities=lambda: [
        {"id": 0, "size": 5, "summary": "old model", "embedding": [1.0] * 1024},
        {"id": 1, "size": 3, "summary": "new model", "embedding": [1.0, 0.0]},
    ])
    embedder = SimpleNamespace(embed_query=lambda q: [1.0, 0.0])
    out = global_search(graph, embedder, "themes?", top=3)
    assert "new model" in out and "old model" not in out


# ── the vector files and the migration ─────────────────────────────────────


@pytest.fixture(autouse=True)
def _close_duckdb():
    yield
    close_all()


def _reembed_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "reembed.py"
    spec = importlib.util.spec_from_file_location("reembed_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Embedder:
    def __init__(self, dim, fail=False):
        self.dim = dim
        self.fail = fail
        self.calls = 0

    def embed_documents(self, texts):
        self.calls += 1
        if self.fail:
            raise RuntimeError("provider down")
        return [[float(len(t))] + [0.5] * (self.dim - 1) for t in texts]


def _store_with(tmp_path, n, dim=4, space="old-model|"):
    store = DuckDBVectorStore(tmp_path, "neo4j", "alice", space=space)
    chunks = [
        Chunk(doc_id="d", index=i, text=f"chunk number {i}", source="doc.pdf",
              metadata={"i": i})
        for i in range(n)
    ]
    for c in chunks:
        c.embedding = [1.0] * dim
    store.upsert(chunks)
    close_all()  # release the file, as stopping the API would
    return store.path, {c.id: c.text for c in chunks}


def _read(path):
    conn = duckdb.connect(str(path), read_only=True)
    try:
        cur = conn.cursor()
        dtype = cur.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'chunks' AND column_name = 'embedding'"
        ).fetchone()[0]
        rows = cur.execute("SELECT id, text, metadata, embedding FROM chunks").fetchall()
        return dtype, rows, read_space(cur)
    finally:
        conn.close()


def test_a_new_vector_file_records_the_space_that_wrote_it(tmp_path):
    path, _ = _store_with(tmp_path, 2, space="qwen|")
    assert _read(path)[2] == "qwen|"


def test_reembed_rewrites_width_keeps_every_chunk_and_marks_the_file(tmp_path):
    mod = _reembed_module()
    path, texts = _store_with(tmp_path, 300, dim=4)

    outcome = mod.reembed_file(path, _Embedder(dim=6), "new-model|", batch=128,
                               log=lambda *_: None)

    dtype, rows, marker = _read(path)
    assert outcome == "done"
    assert dtype == "FLOAT[6]"
    assert {r[0]: r[1] for r in rows} == texts  # every id, every text, intact
    assert all(r[2] for r in rows)  # metadata carried over
    assert all(r[3][0] == float(len(r[1])) for r in rows)  # each row its own vector
    assert marker == "new-model|"


def test_reembed_skips_a_current_file_unless_forced(tmp_path):
    mod = _reembed_module()
    path, _ = _store_with(tmp_path, 3)
    mod.reembed_file(path, _Embedder(dim=6), "new|", log=lambda *_: None)

    again = _Embedder(dim=6)
    assert mod.reembed_file(path, again, "new|", log=lambda *_: None) == "current"
    assert again.calls == 0
    assert mod.reembed_file(path, again, "new|", force=True, log=lambda *_: None) == "done"


def test_a_failed_reembed_leaves_the_file_as_it_was(tmp_path):
    mod = _reembed_module()
    path, _ = _store_with(tmp_path, 3, dim=4)
    before = _read(path)

    with pytest.raises(RuntimeError):
        mod.reembed_file(path, _Embedder(dim=6, fail=True), "new|", log=lambda *_: None)

    assert _read(path) == before


def _empty_store(tmp_path, dim, space):
    store = DuckDBVectorStore(tmp_path, "neo4j", "alice", space=space)
    store.setup(dim)  # the table exists, at this width, with no rows
    close_all()
    return store.path


@pytest.mark.parametrize("old_space", ["old-model|", "new|"])
def test_an_empty_file_at_the_old_width_is_left_usable(tmp_path, old_space):
    # Found on the first production run: a shelf with no chunks kept its
    # FLOAT[1024] table, got stamped current, and the API then refused it.
    # "new|" is a file an earlier version of the script already stamped.
    mod = _reembed_module()
    path = _empty_store(tmp_path, dim=4, space=old_space)

    assert mod.reembed_file(path, _Embedder(dim=6), "new|", log=lambda *_: None) == "empty"

    store = DuckDBVectorStore(tmp_path, "neo4j", "alice", space="new|")
    store.setup(6)  # raised StorageError before the fix
    close_all()
    assert _read(store.path)[0] == "FLOAT[6]"
    assert _read(store.path)[2] == "new|"


def test_a_run_interrupted_mid_file_is_picked_up_cleanly(tmp_path):
    mod = _reembed_module()
    path, _ = _store_with(tmp_path, 3)
    conn = duckdb.connect(str(path))
    conn.execute("CREATE TABLE chunks_reembed (id TEXT, junk INT)")  # the leftover
    conn.close()

    assert mod.reembed_file(path, _Embedder(dim=6), "new|", log=lambda *_: None) == "done"
    assert _read(path)[0] == "FLOAT[6]"
