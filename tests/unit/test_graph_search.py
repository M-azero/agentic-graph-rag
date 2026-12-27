"""Graph and keyword search within one corpus.

Measured on the eval suite before this change: the graph leg put the right
passage first for about half the questions (MRR 0.67) and never found 3 of 29,
and fusing it with the other legs scored below vector search alone. Two causes:

  - The fulltext indexes are shared by every corpus, and the corpus filter ran
    on a fixed x4 over-fetch, so other shelves' copies of the same documents
    took every slot: "What is the Pallet Pilot?" got no seeds at all.
  - Chunks scored the sum over every entity they mentioned, so the passages
    naming the most neighbors won, whatever the question named.
"""

from __future__ import annotations

from graphrag.retrieval.graph_augmented import GraphAugmentedRetriever
from graphrag.storage.graph import neo4j_store
from graphrag.storage.graph.neo4j_store import Neo4jGraphStore, _lucene_query


def test_the_query_keeps_the_words_that_name_something():
    assert _lucene_query("What is the Pallet Pilot and who makes it?") == "pallet pilot makes"
    assert _lucene_query("Who are Acme's competitors?") == "acme competitors"


def test_a_query_of_only_stop_words_is_searched_whole():
    assert _lucene_query("what is it?") == "what is it\\?"


def test_lucene_syntax_in_a_question_is_escaped():
    assert _lucene_query("C++ (beta) vs foo:bar") == "c\\+\\+ beta foo\\:bar"


def test_entity_names_are_boosted_over_descriptions():
    q = _lucene_query("Pallet Pilot", {"name": 2.0, "description": 1.0})
    assert q == "name:(pallet pilot)^2 description:(pallet pilot)^1"


class _Store(Neo4jGraphStore):
    """The store's query logic, over canned index results."""

    def __init__(self, pages):
        self._corpus = "mine"
        self.pages = pages      # fetch size -> (seen, this corpus's hits)
        self.fetches = []
        self.last = None

    def _run(self, query, **params):
        self.last = params
        if "queryNodes" in query:
            self.fetches.append(params["fetch"])
            seen, mine = self.pages(params["fetch"])
            return [{"seen": seen, "mine": mine[: params["k"]]}]
        return []


def _hits(n, prefix="e"):
    return [{"props": {"name": f"{prefix}{i}", "id": f"c{i}"}, "score": 10.0 - i} for i in range(n)]


def test_the_fetch_grows_until_this_corpus_has_its_hits():
    # Other corpora fill the index's top results: only a bigger fetch reaches ours.
    store = _Store(lambda fetch: (fetch, _hits(5) if fetch >= 1024 else _hits(1)))
    names = store.fulltext_entities("pallet pilot", k=5)
    assert names == [f"e{i}" for i in range(5)]
    assert store.fetches == [64, 256, 1024]


def test_the_fetch_stops_when_the_index_runs_out():
    store = _Store(lambda fetch: (30, _hits(2)))   # Lucene had only 30 matches
    assert len(store.fulltext_entities("x", k=5)) == 2
    assert store.fetches == [64]


def test_the_fetch_is_capped():
    store = _Store(lambda fetch: (fetch, []))
    assert store.fulltext_chunks("x", k=8) == []
    assert store.fetches[-1] == neo4j_store._FETCH_CAP


def test_seed_weights_are_relative_to_the_best_match():
    store = _Store(lambda fetch: (3, _hits(3)))
    scored = store.scored_entities("x", k=3)
    assert scored[0] == ("e0", 1.0)
    assert scored[2] == ("e2", 0.8)


def test_the_walk_carries_each_seed_and_its_weight():
    store = _Store(lambda fetch: (0, []))
    store.expand_chunks(["Pallet Pilot", "Acme"], hops=2, limit=12, weights=[1.0, 0.5])
    assert store.last["seeds"] == [{"key": "pallet pilot", "w": 1.0}, {"key": "acme", "w": 0.5}]


def test_missing_or_mismatched_weights_count_every_seed_the_same():
    store = _Store(lambda fetch: (0, []))
    store.expand_chunks(["a", "b"], weights=[0.3])
    assert [s["w"] for s in store.last["seeds"]] == [1.0, 1.0]


def test_the_retriever_passes_the_seed_weights_on():
    class _Graph:
        def scored_entities(self, query, k=5):
            return [("pallet pilot", 1.0), ("acme", 0.4)]

        def expand_chunks(self, names, hops=2, limit=12, weights=None):
            self.call = (names, weights)
            return []

    graph = _Graph()
    GraphAugmentedRetriever(graph, hops=2).retrieve("q", 10)
    assert graph.call == (["pallet pilot", "acme"], [1.0, 0.4])
