"""The input guard and the relevance gate run side by side.

The eval harness measured them at about 1.4 s and 3.4 s a question, run one
after the other: an off-topic refusal took 6-9 s. Each needs only the
question, so they now overlap, and the decision must not change with it:

  - the probe starts while the guard is still judging;
  - a block still outranks an off-topic refusal;
  - a blocked question's probe is settled and paid for, not left running.
"""

from __future__ import annotations

import asyncio
import threading

from fastapi.testclient import TestClient
from test_query_billing import USER_KEY, _FakeKeyStore, _Service, bookings  # noqa: F401

from graphrag.api.app import create_app
from graphrag.config.settings import APICfg, AuthCfg, RetrievalCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.safety.guardrails import GuardVerdict


class _Guard:
    """An input guard that answers only once the probe is under way.

    Sequential code can never satisfy it: the probe would start after the
    guard returned. Waits up to two seconds, then fails the request.
    """

    enabled = True

    def __init__(self, block: bool = False) -> None:
        self.block = block
        self.probe_started = threading.Event()   # the probe runs in a thread
        self.saw_probe = False

    async def check_input(self, question, context=None, corpus=None):
        for _ in range(200):
            if self.probe_started.is_set():
                self.saw_probe = True
                break
            await asyncio.sleep(0.01)
        if self.block:
            return GuardVerdict.block("Not that.", checked=True)
        return GuardVerdict.allow()

    async def check_output(self, input_text, output_text, **kwargs):
        return GuardVerdict.allow()


class _WatchedService(_Service):
    def __init__(self, guard: _Guard, top_score: float) -> None:
        super().__init__(top_score=top_score)
        self.guard = guard

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        self.guard.probe_started.set()
        return super().search(query, k=k, user_id=user_id, meter=meter, shelf=shelf)


def _client(service, guard) -> TestClient:
    settings = Settings(
        api=APICfg(docs_enabled=False, stream=False),
        auth=AuthCfg(enabled=True),
        retrieval=RetrievalCfg(min_relevance=0.5),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0")
    container = Container(settings, secrets)
    container.__dict__["guardrails"] = guard
    app = create_app(container)
    app.state.key_store = _FakeKeyStore()
    app.state.query_service = service
    return TestClient(app, raise_server_exceptions=False)


def _ask(client, path="/query", body=None):
    response = client.post(
        path,
        json=body or {"question": "is this covered?", "stream": False},
        headers={"Authorization": f"Bearer {USER_KEY}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_probe_runs_while_the_guard_judges(bookings):  # noqa: F811
    guard = _Guard()
    body = _ask(_client(_WatchedService(guard, top_score=0.9), guard))
    assert guard.saw_probe, "the gate waited for the guard"
    assert body["answer"].startswith("An answer")


def test_an_off_topic_question_is_refused_after_both(bookings):  # noqa: F811
    guard = _Guard()
    body = _ask(_client(_WatchedService(guard, top_score=0.01), guard))
    assert guard.saw_probe
    assert "couldn't find anything" in body["answer"]
    assert bookings[0]["input_tokens"] == 500   # the probe, paid for


def test_a_block_outranks_the_off_topic_refusal_and_pays_for_its_probe(bookings):  # noqa: F811
    guard = _Guard(block=True)
    service = _WatchedService(guard, top_score=0.01)   # the gate would refuse too
    body = _ask(_client(service, guard))
    assert body["answer"] == "Not that."
    assert body["safety"]["action"] == "block"
    assert len(service.meters) == 1, "the agent ran on a blocked question"
    assert len(bookings) == 1
    assert bookings[0]["input_tokens"] == 500
    assert bookings[0]["meta"]["refused"] == "blocked"


def test_compare_screens_the_same_way(bookings):  # noqa: F811
    guard = _Guard(block=True)
    service = _WatchedService(guard, top_score=0.9)
    body = _ask(_client(service, guard), "/compare", {"subjects": ["a", "b"]})
    assert guard.saw_probe
    assert body["answer"] == "Not that."
    assert bookings[0]["meta"]["refused"] == "blocked"
