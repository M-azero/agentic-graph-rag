"""Deleting a conversation, and your own account, removes everything.

"Delete" used to mean "hide" in two places: a deleted chat kept its messages,
and neither a deleted chat nor a purged account touched the assistant's saved
memory of the conversation. These pin the real behaviour: the transcript, the
memory and (for an account) every row go, behind a password check.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
import pytest_asyncio
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import func, select

from graphrag.accounts import AccountService, PgKeyStore
from graphrag.agent.memory import memory_key, memory_prefix
from graphrag.api.app import create_app
from graphrag.api.deps import SESSION_COOKIE
from graphrag.container import Container
from graphrag.db.engine import session_scope
from graphrag.db.models import AuditLog, Message, Thread, User
from tests.integration.conftest import relax_auth_limits, requires_db

pytestmark = [pytest.mark.integration, requires_db]

EMAIL = "alice@example.com"
PASSWORD = "correct-horse-battery"


@pytest_asyncio.fixture
async def app(db, email_sender):
    container = Container()
    container.settings.auth.enabled = True
    container.settings.storage.vector.provider = "duckdb"
    container.settings.agent.memory = True
    relax_auth_limits(container)
    # Memory the test can look into, standing in for Postgres or Redis.
    container.__dict__["checkpointer"] = InMemorySaver()

    application = create_app(container)
    application.state.db = db
    application.state.accounts = AccountService(db, container.settings, email_sender)
    application.state.key_store = PgKeyStore(db)
    return application


@pytest_asyncio.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _saver(client) -> InMemorySaver:
    return client._transport.app.state.container.checkpointer


def _db(client):
    return client._transport.app.state.db


async def _signup(client, email_sender, email: str = EMAIL) -> dict:
    await client.post("/auth/signup", json={"email": email, "password": PASSWORD})
    r = await client.post(
        "/auth/verify", json={"email": email, "code": email_sender.last_code(email)}
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _remember(saver, *keys: str) -> None:
    for key in keys:
        config = {"configurable": {"thread_id": key, "checkpoint_ns": ""}}
        await saver.aput(config, empty_checkpoint(), {}, {})


async def _remembered(saver) -> set[str]:
    return {i.config["configurable"]["thread_id"] async for i in saver.alist(None)}


# -- one conversation ----------------------------------------------------------

async def test_deleting_a_conversation_removes_its_messages_and_memory(client, email_sender):
    me = await _signup(client, email_sender)
    keep = (await client.post("/threads", json={"title": "keep"})).json()["id"]
    gone = (await client.post("/threads", json={"title": "gone"})).json()["id"]

    async with session_scope(_db(client)) as s:
        s.add(Message(thread_id=uuid.UUID(gone), role="user", content="secret question"))

    saver = _saver(client)
    tenant = me["tenant_id"]
    await _remember(saver, memory_key(tenant, None, gone), memory_key(tenant, None, keep))

    assert (await client.delete(f"/threads/{gone}")).status_code == 200

    async with session_scope(_db(client)) as s:
        assert await s.get(Thread, uuid.UUID(gone)) is None
        left = (
            await s.execute(
                select(func.count()).select_from(Message).where(
                    Message.thread_id == uuid.UUID(gone)
                )
            )
        ).scalar_one()
    assert left == 0
    assert await _remembered(saver) == {memory_key(tenant, None, keep)}


# -- the whole account ---------------------------------------------------------

async def test_the_wrong_password_deletes_nothing(client, email_sender):
    await _signup(client, email_sender)
    r = await client.post("/auth/delete-account", json={"password": "not-it"})
    assert r.status_code == 400
    assert (await client.get("/auth/me")).status_code == 200


async def test_deleting_your_account_removes_everything(client, email_sender):
    me = await _signup(client, email_sender)
    await client.post("/threads", json={"title": "will be gone"})
    saver = _saver(client)
    prefix = memory_prefix(me["tenant_id"], None)
    await _remember(saver, prefix + "t1", prefix + "mcp-abc", "someone-else:t9")

    r = await client.post("/auth/delete-account", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    # The cookie is cleared, and the session behind it is gone with the account.
    assert SESSION_COOKIE not in client.cookies or not client.cookies.get(SESSION_COOKIE)
    assert (await client.get("/auth/me")).status_code == 401

    async with session_scope(_db(client)) as s:
        assert (
            await s.execute(select(User).where(User.email == EMAIL))
        ).scalar_one_or_none() is None
        audit = (
            await s.execute(select(AuditLog).where(AuditLog.action == "user.self_delete"))
        ).scalars().all()
    assert len(audit) == 1
    assert EMAIL not in str(audit[0].detail)

    assert await _remembered(saver) == {"someone-else:t9"}

    login = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert login.status_code == 401


async def test_the_only_admin_cannot_delete_themselves(client, email_sender):
    me = await _signup(client, email_sender)
    async with session_scope(_db(client)) as s:
        user = await s.get(User, uuid.UUID(me["user_id"]))
        user.role = "admin"

    r = await client.post("/auth/delete-account", json={"password": PASSWORD})
    assert r.status_code == 409
    assert (await client.get("/auth/me")).status_code == 200


async def test_an_admin_can_leave_when_another_admin_remains(client, email_sender):
    first = await _signup(client, email_sender, "first@example.com")
    client.cookies.clear()
    second = await _signup(client, email_sender, "second@example.com")
    async with session_scope(_db(client)) as s:
        for uid in (first["user_id"], second["user_id"]):
            (await s.get(User, uuid.UUID(uid))).role = "admin"

    r = await client.post("/auth/delete-account", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
