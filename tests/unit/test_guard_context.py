"""The output guard judges an answer against what it was built from.

Seen 2026-12-04: "whats the files talking about?" passed the gate, the agent
answered from `global_search` (community summaries), and the groundedness
judge withheld the answer as ungrounded (1.00) — it had been sent the top
retrieved chunks only, never the summaries the answer came from.

Seen again 2026-12-27, with the summaries sent: in 4,000-character slices, to
a judge whose policy reads 2,000 characters of each document and 8,000 in
all. Half of every summary was cut on the guard's side without a word. The
evidence is now cut to the judge's own limits here, cited sources first.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from graphrag.api.app import create_app
from graphrag.api.routers.query import _MAX_GUARD_DOCS, _context_docs
from graphrag.config.settings import APICfg, AuthCfg, RetrievalCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.safety.guardrails import GuardVerdict

# The guard policy's judge limits (`judge.max_context_doc_chars`,
# `max_total_doc_chars`), which `_context_docs` defaults to.
PER_DOC = 2000
TOTAL = 8000


def _chunks(n: int) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(chunk_id=f"c{i}", text=f"chunk {i}", source="doc.md",
                       score=0.9, retriever="vector")
        for i in range(n)
    ]


def test_without_graph_text_the_chunks_are_sent_as_before():
    docs = _context_docs(_chunks(12))
    assert [d["id"] for d in docs] == [f"c{i}" for i in range(_MAX_GUARD_DOCS)]


def test_graph_text_comes_first_and_chunks_fill_the_rest():
    graph = [{"source": "community-summaries", "text": "Arctic surveys by Kestrel Labs."}]
    docs = _context_docs(_chunks(12), graph)

    assert docs[0]["source"] == "community-summaries"
    assert docs[0]["text"] == "Arctic surveys by Kestrel Labs."
    assert len(docs) == _MAX_GUARD_DOCS
    assert [d["id"] for d in docs[1:]] == [f"c{i}" for i in range(_MAX_GUARD_DOCS - 1)]


def test_a_long_summary_is_split_at_the_judges_limit_and_leaves_room_for_chunks():
    long = "x" * (PER_DOC * 10)  # far more than the judge reads
    docs = _context_docs(_chunks(12), [{"source": "community-summaries", "text": long}])

    graph_docs = [d for d in docs if d["source"] == "community-summaries"]
    assert len(graph_docs) == 2  # uncited: half the budget, then the chunks
    assert all(len(d["text"]) <= PER_DOC for d in docs)
    assert sum(len(d["text"]) for d in docs) <= TOTAL
    assert len(docs) == _MAX_GUARD_DOCS
    assert len({d["id"] for d in docs}) == len(docs)


def test_a_cited_summary_is_the_evidence_and_is_not_capped():
    # An overview of the files cites the community summaries and nothing else,
    # so the whole budget goes to them, in slices the judge reads in full.
    long = "y" * (PER_DOC * 10)
    docs = _context_docs(
        _chunks(12), [{"source": "community-summaries", "text": long}],
        cited={"community-summaries"},
    )
    assert [d["source"] for d in docs] == ["community-summaries"] * 4
    assert all(len(d["text"]) == PER_DOC for d in docs)


def test_cited_chunks_come_before_the_ones_the_answer_did_not_use():
    chunks = [
        RetrievedChunk(chunk_id=f"c{i}", text=f"chunk {i}", source=f"doc{i}.md",
                       score=0.9, retriever="vector")
        for i in range(5)
    ]
    docs = _context_docs(chunks, cited={"doc3.md"})
    assert docs[0]["id"] == "c3"
    assert {d["id"] for d in docs} == {f"c{i}" for i in range(5)}


def test_nothing_is_sent_past_the_judges_reading_limits():
    big = [
        RetrievedChunk(chunk_id=f"c{i}", text="z" * 3500, source="big.md",
                       score=0.9, retriever="vector")
        for i in range(6)
    ]
    docs = _context_docs(big)
    assert all(len(d["text"]) <= PER_DOC for d in docs)
    assert sum(len(d["text"]) for d in docs) == TOTAL


# -- through the API ----------------------------------------------------------


class _Service:
    review_enabled = False

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        return [RetrievedChunk(chunk_id="c1", text="Entry 1", source="log.md", score=0.9,
                               retriever="vector", metadata={"rerank_calibrated": True})]

    async def aanswer(self, question, meter=None, **kwargs):
        return QueryResult(
            answer="The files are an Arctic survey log. [source: community-summaries]",
            sources=self.search(question),
            source_labels=["community-summaries"],
            graph_context=[{"source": "community-summaries",
                            "text": "This cluster centres on Arctic sea-ice surveys."}],
        )


class _RecordingGuard:
    enabled = True

    def __init__(self):
        self.docs = None

    async def check_input(self, text, **kw):
        return GuardVerdict.allow()

    async def check_output(self, question, answer, docs=None, **kw):
        self.docs = docs
        return GuardVerdict.allow()


@pytest.mark.parametrize("stream", [False, True])
def test_the_guard_sees_the_summaries_the_answer_came_from(stream):
    settings = Settings(
        api=APICfg(docs_enabled=False, stream=False, rate_limit="1000/minute"),
        auth=AuthCfg(enabled=False),
        retrieval=RetrievalCfg(min_relevance=0.3),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0")
    app = create_app(Container(settings, secrets))
    app.state.query_service = _Service()
    guard = _RecordingGuard()
    app.state.container.__dict__["guardrails"] = guard
    client = TestClient(app, raise_server_exceptions=True)

    r = client.post("/query", json={"question": "what are the files about?", "stream": stream},
                    headers={"X-User-Id": "alice"})

    assert r.status_code == 200, r.text
    assert guard.docs is not None
    assert guard.docs[0]["source"] == "community-summaries"
    assert "Arctic sea-ice" in guard.docs[0]["text"]
    assert any(d["id"] == "c1" for d in guard.docs)
