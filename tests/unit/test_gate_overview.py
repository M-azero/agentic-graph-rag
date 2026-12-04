"""Questions about the shelf itself get past the relevance gate.

Production, 2026-12-04: five phrasings of "what are the files about?" over a
shelf of lecture slides were all refused (reranker top 0.0001-0.002 against a
0.5 gate). No single passage answers a question about the whole collection,
so a reranker scores them all near zero — and since a refusal has no answer
to stream, the chat looked broken as well.
"""

from __future__ import annotations

import pytest
from test_query_billing import USER_KEY, _client, _gate_count, _Service, bookings  # noqa: F401

from graphrag.retrieval.overview import about_the_shelf


@pytest.mark.parametrize(
    "question",
    [
        # what the user actually typed, typos included
        "whats the files talking about?",
        "whats the files stand on?",
        "whats in the files?",
        "what the files talk about?",
        "what the files talk about ?",
        # other everyday phrasings
        "What is this PDF about?",
        "summarize the slides",
        "Summarise my lecture notes",
        "give me an overview",
        "What topics are covered?",
        "what are these about",
        "what do my uploaded documents say about pricing?",
        "عن ماذا تتحدث الملفات؟",
    ],
)
def test_questions_about_the_documents_are_recognised(question):
    assert about_the_shelf(question)


@pytest.mark.parametrize(
    "question",
    [
        "whats the fastes car ?",
        "hi",
        "Who founded Northwind Robotics?",
        # ambiguous nouns that are not the user's documents
        "what are the notes in a C major scale?",
        "what are the sources of the Nile?",
        "what is the paper size of A4?",
        "how do I compress files in linux",
        "",
    ],
)
def test_other_questions_are_left_to_the_gate(question):
    assert not about_the_shelf(question)


def _ask_this(client, question):
    response = client.post(
        "/query",
        json={"question": question, "stream": False},
        headers={"Authorization": f"Bearer {USER_KEY}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_an_overview_question_reaches_the_agent_despite_a_low_score(bookings):  # noqa: F811
    service = _Service(top_score=0.002)  # what Qwen3-Reranker gave in production
    before = _gate_count("overview")

    body = _ask_this(_client(service), "whats the files talking about?")

    assert body["answer"].startswith("An answer")  # the agent ran
    assert _gate_count("overview") == before + 1


def test_the_same_score_still_refuses_an_off_topic_question(bookings):  # noqa: F811
    service = _Service(top_score=0.002)
    body = _ask_this(_client(service), "whats the fastes car ?")
    assert "couldn't find anything" in body["answer"]


def test_an_empty_shelf_is_still_refused(bookings, monkeypatch):  # noqa: F811
    # Nothing to give an overview of: the probe found no chunks at all.
    service = _Service(top_score=0.002)
    monkeypatch.setattr(service, "search", lambda *a, **k: [])
    body = _ask_this(_client(service), "what are the files about?")
    assert "couldn't find anything" in body["answer"]
