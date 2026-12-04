"""Community summaries: rebuilt after every ingest, re-written only on change.

Every upload used to regenerate every summary — up to `max_communities` LLM
calls in a row — so the bigger the shelf, the longer each upload took, even for
a one-page document. A summary is now stored with a hash of the exact prompt
that wrote it, and a cluster whose prompt comes out the same keeps it.
"""

from __future__ import annotations

import random
import threading
from types import SimpleNamespace

from graphrag.config.settings import CommunityCfg
from graphrag.ingestion.enrich import build_communities

# Two separate clusters of three entities each.
_ALPHA = [("ada", "bob"), ("bob", "cy")]
_OMEGA = [("xia", "yan"), ("yan", "zed")]


class _Graph:
    def __init__(self, edges, stored=None):
        self.edges = list(edges)
        self.stored = list(stored or [])

    def entity_edges(self, limit=20000):
        return list(self.edges)

    def all_entities(self, limit=5000):
        keys = sorted({k for edge in self.edges for k in edge})
        return [{"key": k, "name": k.title()} for k in keys]

    def communities(self):
        return [dict(r) for r in self.stored]

    def replace_communities(self, rows):
        self.stored = [dict(r) for r in rows]


class _LLM:
    """Summarizes by echoing the entity line; counts calls across threads."""

    def __init__(self, barrier=None, fail_on=None):
        self._barrier = barrier
        self._fail_on = fail_on
        self._lock = threading.Lock()
        self.calls = 0

    def invoke(self, prompt):
        with self._lock:
            self.calls += 1
        if self._barrier is not None:
            self._barrier.wait()
        line = next(ln for ln in prompt.splitlines() if ln.startswith("Entities"))
        if self._fail_on and self._fail_on in line:
            raise RuntimeError("provider down")
        return SimpleNamespace(content=f"About {line}")


class _Embedder:
    def __init__(self):
        self.batches: list[list[str]] = []

    def embed_documents(self, texts):
        self.batches.append(list(texts))
        return [[float(len(t)), 1.0] for t in texts]


_CFG = CommunityCfg(min_size=3, max_communities=12)


def _build(graph, llm=None, embedder=None, workers=1, previous=None):
    return build_communities(
        graph, embedder or _Embedder(), llm or _LLM(), _CFG,
        previous=previous, workers=workers,
    )


def test_first_build_summarizes_every_cluster():
    graph, llm = _Graph(_ALPHA + _OMEGA), _LLM()
    built = _build(graph, llm)
    assert (built.total, built.summarized, built.reused) == (2, 2, 0)
    assert llm.calls == 2
    assert all(r["signature"] for r in graph.stored)


def test_unchanged_graph_costs_no_llm_calls():
    graph = _Graph(_ALPHA + _OMEGA)
    _build(graph)
    before = graph.communities()

    llm, embedder = _LLM(), _Embedder()
    built = _build(graph, llm, embedder)

    assert (built.total, built.summarized, built.reused) == (2, 0, 2)
    assert llm.calls == 0
    # Re-embedded in one batch — a cache hit per summary in production.
    assert len(embedder.batches) == 1
    assert graph.communities() == before


def test_only_the_changed_cluster_is_resummarized():
    graph = _Graph(_ALPHA + _OMEGA)
    _build(graph)
    graph.edges.append(("cy", "dee"))  # the new document touched ALPHA only

    llm, embedder = _LLM(), _Embedder()
    built = _build(graph, llm, embedder)

    assert (built.summarized, built.reused) == (1, 1)
    assert llm.calls == 1
    assert any("Dee" in r["summary"] for r in graph.stored)


def test_edge_order_from_the_graph_does_not_defeat_reuse():
    # Neo4j returns edges in no promised order; an unchanged cluster has to
    # produce an unchanged prompt regardless.
    edges = _ALPHA + _OMEGA + [("ada", "cy"), ("xia", "zed")]
    graph = _Graph(edges)
    _build(graph)
    random.Random(7).shuffle(graph.edges)

    llm = _LLM()
    built = _build(graph, llm)
    assert llm.calls == 0
    assert built.reused == 2


def test_snapshot_taken_before_a_reingest_is_reused():
    # Re-ingesting a document deletes the shelf's summaries before the rebuild;
    # the pipeline hands over what was there first.
    graph = _Graph(_ALPHA + _OMEGA)
    _build(graph)
    snapshot = graph.communities()
    graph.stored = []  # what delete_document does to them

    llm = _LLM()
    built = _build(graph, llm, previous=snapshot)
    assert llm.calls == 0
    assert built.reused == 2


def test_summaries_from_before_signatures_existed_are_rewritten():
    graph = _Graph(_ALPHA, stored=[{"id": 0, "summary": "old", "embedding": [1.0]}])
    llm = _LLM()
    built = _build(graph, llm)
    assert llm.calls == 1
    assert built.summarized == 1
    assert graph.stored[0]["summary"] != "old"


def test_reused_summary_takes_the_current_embedders_vector():
    # A stored vector belongs to the model that wrote it. Carried across an
    # embedding-model change, global_search would compare two vector spaces.
    graph = _Graph(_ALPHA)
    _build(graph)
    graph.stored[0]["embedding"] = [9.0] * 1024  # written by the old model

    llm, embedder = _LLM(), _Embedder()
    _build(graph, llm, embedder)
    assert llm.calls == 0
    assert embedder.batches == [[graph.stored[0]["summary"]]]
    assert len(graph.stored[0]["embedding"]) == 2


def test_new_summaries_are_written_in_parallel():
    # Both calls must be in flight at once to pass the barrier; written one at
    # a time, the first waits alone and times out.
    graph = _Graph(_ALPHA + _OMEGA)
    llm = _LLM(barrier=threading.Barrier(2, timeout=5))
    built = _build(graph, llm, workers=2)
    assert built.summarized == 2


def test_a_failed_summary_is_left_out_and_retried_next_time():
    graph = _Graph(_ALPHA + _OMEGA)
    built = _build(graph, _LLM(fail_on="Xia"))
    assert built.total == 1

    llm = _LLM()
    built = _build(graph, llm)
    assert llm.calls == 1  # only the one that failed
    assert (built.total, built.reused) == (2, 1)
