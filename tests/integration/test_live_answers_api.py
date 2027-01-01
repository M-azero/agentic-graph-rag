"""Asking in one chat and opening another, over HTTP and against real Postgres.

The page that asks is only a reader. It may leave (another chat, a reload, a
lost connection), and the answer is still written and still saved.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select

from graphrag.accounts import AccountService, PgKeyStore
from graphrag.agent.live import ANSWER, active_channel
from graphrag.api.app import create_app
from graphrag.container import Container
from graphrag.core.types import QueryResult
from graphrag.db.engine import session_scope
from graphrag.db.models import Message, UsageEvent
from graphrag.limits import LimitService
from graphrag.usage import UsageRecorder
from tests.integration.conftest import relax_auth_limits, requires_db
from tests.unit.test_limits_service import FakeRedis

pytestmark = [pytest.mark.integration, requires_db]

PASSWORD = "correct-horse-battery"


class HeldAnswers:
    """Writes half an answer, then waits until the test lets it go on."""

    review_enabled = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.written: dict[str, asyncio.Event] = {}
        self.go_on: dict[str, asyncio.Event] = {}

    def _hold(self, question: str) -> tuple[asyncio.Event, asyncio.Event]:
        return (
            self.written.setdefault(question, asyncio.Event()),
            self.go_on.setdefault(question, asyncio.Event()),
        )

    async def aanswer(self, question, meter=None, **_kwargs):
        self.calls.append(question)
        written, go_on = self._hold(question)
        if meter is not None:
            meter.input_tokens, meter.output_tokens = 900, 40
        channel = active_channel()
        if channel is not None:
            channel.draft(ANSWER)
            channel.token("The first half ")
        written.set()
        await go_on.wait()
        if channel is not None:
            channel.token("and the second.")
            channel.end()
        return QueryResult(
            answer=f"The whole answer to: {question}", sources=[], tool_calls=[],
            input_tokens=900, output_tokens=40,
        )


@pytest_asyncio.fixture
async def app(db, email_sender):
    container = Container()
    container.settings.auth.enabled = True
    container.settings.safety.enabled = False
    container.settings.retrieval.min_relevance = 0.0
    container.settings.router.enabled = False
    container.settings.storage.vector.provider = "duckdb"
    relax_auth_limits(container)

    app = create_app(container)
    app.state.db = db
    app.state.accounts = AccountService(db, container.settings, email_sender)
    app.state.key_store = PgKeyStore(db)
    app.state.limits = LimitService(db, FakeRedis())
    app.state.usage = UsageRecorder(db, app.state.limits)
    app.state.query_service = HeldAnswers()
    yield app
    await app.state.live_answers.stop_all()


async def _register(app, email_sender, email: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    await client.post("/auth/signup", json={"email": email, "password": PASSWORD})
    r = await client.post(
        "/auth/verify", json={"email": email, "code": email_sender.last_code(email)}
    )
    assert r.status_code == 200, r.text
    client.user_id = r.json()["user_id"]
    return client


@pytest_asyncio.fixture
async def alice(app, email_sender):
    client = await _register(app, email_sender, "alice@example.com")
    yield client
    await client.aclose()


async def _chat(client) -> str:
    return (await client.post("/threads", json={})).json()["id"]


def _ask(client, thread: str, question: str) -> asyncio.Task:
    """Ask the way the page does, on a connection that can be dropped."""
    return asyncio.create_task(client.post(
        "/query", json={"question": question, "thread_id": thread, "stream": True}
    ))


async def _leave(reader: asyncio.Task) -> None:
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader


async def _half_written(app, question: str) -> None:
    written, _ = app.state.query_service._hold(question)
    await asyncio.wait_for(written.wait(), 10)


def _events(response) -> list[tuple[str, str]]:
    out, name, data = [], "", []
    for line in response.text.splitlines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and name:
            out.append((name, "\n".join(data)))
            name, data = "", []
    return out


def _final(response) -> str:
    return json.loads(dict(_events(response))["final"])["answer"]


async def test_opening_another_chat_does_not_kill_the_answer(app, alice):
    service = app.state.query_service
    first, second = await _chat(alice), await _chat(alice)

    page = _ask(alice, first, "one")
    await _half_written(app, "one")
    await _leave(page)  # the person opens another chat

    # The list already has its name, and says it is being answered.
    listed = {t["id"]: t for t in (await alice.get("/threads")).json()["threads"]}
    assert listed[first]["title"] == "one" and listed[first]["answering"]
    assert not listed[second]["answering"]

    # The other chat answers meanwhile.
    page = _ask(alice, second, "two")
    await _half_written(app, "two")
    service.go_on["two"].set()
    assert _final(await asyncio.wait_for(page, 10)) == "The whole answer to: two"

    # Back in the first one: the question is there, and the rest of the answer
    # arrives after everything that was said while nobody watched.
    body = (await alice.get(f"/threads/{first}/messages")).json()
    assert body["thread"]["answering"]
    assert [(m["role"], m["content"]) for m in body["messages"]] == [("user", "one")]
    back = asyncio.create_task(alice.get(f"/threads/{first}/live"))
    await asyncio.sleep(0.1)
    service.go_on["one"].set()
    seen = await asyncio.wait_for(back, 10)
    said = "".join(data for name, data in _events(seen) if name == "token")
    assert said.startswith("The first half ") and said.endswith("and the second.")
    assert _final(seen) == "The whole answer to: one"

    body = (await alice.get(f"/threads/{first}/messages")).json()
    assert not body["thread"]["answering"]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]


async def test_an_answer_nobody_waited_for_is_saved(app, alice):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")
    await _leave(page)
    app.state.query_service.go_on["one"].set()
    for _ in range(100):
        body = (await alice.get(f"/threads/{thread}/messages")).json()
        if not body["thread"]["answering"]:
            break
        await asyncio.sleep(0.05)
    assert [m["content"] for m in body["messages"]] == ["one", "The whole answer to: one"]


async def test_stopping_keeps_the_question_saves_no_answer_and_still_counts(app, alice, db):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")

    r = await alice.post(f"/threads/{thread}/stop")
    assert r.status_code == 200 and r.json()["message"] == "Stopped."
    assert [n for n, _ in _events(await asyncio.wait_for(page, 10))][-2:] == ["stopped", "done"]
    body = (await alice.get(f"/threads/{thread}/messages")).json()
    assert not body["thread"]["answering"]
    assert [m["content"] for m in body["messages"]] == ["one"]
    # Twice is not an error: it may have finished while the click was on its way.
    assert (await alice.post(f"/threads/{thread}/stop")).status_code == 200

    async with session_scope(db) as s:
        kinds = dict((await s.execute(
            select(UsageEvent.kind, func.sum(UsageEvent.amount)).group_by(UsageEvent.kind)
        )).all())
    assert sum(v for k, v in kinds.items() if "token" in k) >= 940

    # Asked again, the question is not in the conversation twice.
    page = _ask(alice, thread, "one")
    app.state.query_service.go_on["one"].set()
    assert _final(await asyncio.wait_for(page, 10)) == "The whole answer to: one"
    body = (await alice.get(f"/threads/{thread}/messages")).json()
    assert [m["content"] for m in body["messages"]] == ["one", "The whole answer to: one"]


async def test_a_second_question_has_to_wait_for_the_first(app, alice):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")
    for stream in (True, False):
        r = await alice.post(
            "/query", json={"question": "two", "thread_id": thread, "stream": stream}
        )
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "still_answering"
    assert app.state.query_service.calls == ["one"]
    app.state.query_service.go_on["one"].set()
    assert _final(await asyncio.wait_for(page, 10)) == "The whole answer to: one"


async def test_deleting_a_chat_stops_what_was_being_written_in_it(app, alice, db):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")
    assert (await alice.delete(f"/threads/{thread}")).status_code == 200
    assert "final" not in [n for n, _ in _events(await asyncio.wait_for(page, 10))]
    async with session_scope(db) as s:
        assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == 0


async def test_nobody_else_can_watch_or_stop_an_answer(app, alice, email_sender):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")
    bob = await _register(app, email_sender, "bob@example.com")
    try:
        assert (await bob.get(f"/threads/{thread}/live")).status_code == 404
        assert (await bob.post(f"/threads/{thread}/stop")).status_code == 404
        assert not any(t["answering"] for t in (await bob.get("/threads")).json()["threads"])
    finally:
        await bob.aclose()
    app.state.query_service.go_on["one"].set()
    assert _final(await asyncio.wait_for(page, 10)) == "The whole answer to: one"


async def test_there_is_nothing_to_follow_in_a_quiet_chat(alice):
    thread = await _chat(alice)
    assert (await alice.get(f"/threads/{thread}/live")).status_code == 404
    r = await alice.post(f"/threads/{thread}/stop")
    assert r.status_code == 200 and r.json()["message"] == "Nothing was being answered."


async def test_deleting_the_account_stops_its_answers(app, alice):
    thread = await _chat(alice)
    page = _ask(alice, thread, "one")
    await _half_written(app, "one")
    r = await alice.post("/auth/delete-account", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    assert "final" not in [n for n, _ in _events(await asyncio.wait_for(page, 10))]
    assert not app.state.live_answers.answering(alice.user_id)
