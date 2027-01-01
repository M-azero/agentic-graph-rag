"""An id in a URL never decides whose data you get.

`/account?id=5151` opens for any number, which looks like a way into other
people's accounts. It is not: no page and no endpoint reads that id, and who
you are comes from the session cookie alone. These tests hold the API to it.
Alice sends Bob's *real* ids every way a URL can carry them, and must get back
either exactly her own data or a 404.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
import pytest_asyncio

from graphrag.accounts import AccountService, PgKeyStore
from graphrag.api.app import create_app
from graphrag.container import Container
from graphrag.db.engine import session_scope
from graphrag.db.models import File, Message
from graphrag.jobs import JobStatus
from tests.integration.conftest import relax_auth_limits, requires_db

pytestmark = [pytest.mark.integration, requires_db]

PASSWORD = "correct-horse-battery"
ALICE = "alice@example.com"
BOB = "bob@example.com"

BOB_SECRET = "bob-only-text-7f3a"


@pytest_asyncio.fixture
async def app(db, email_sender):
    container = Container()
    container.settings.auth.enabled = True
    container.settings.storage.vector.provider = "duckdb"
    relax_auth_limits(container)

    app = create_app(container)
    app.state.db = db
    app.state.accounts = AccountService(db, container.settings, email_sender)
    app.state.key_store = PgKeyStore(db)
    return app


def _browser(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _register(app, email_sender, email: str) -> httpx.AsyncClient:
    client = _browser(app)
    await client.post("/auth/signup", json={"email": email, "password": PASSWORD})
    r = await client.post(
        "/auth/verify", json={"email": email, "code": email_sender.last_code(email)}
    )
    assert r.status_code == 200, r.text
    return client


@pytest_asyncio.fixture
async def alice(app, email_sender):
    client = await _register(app, email_sender, ALICE)
    yield client
    await client.aclose()


@pytest_asyncio.fixture
async def bob(app, db, email_sender):
    """Bob, with one of everything, and the ids an attacker would want."""
    client = await _register(app, email_sender, BOB)
    me = (await client.get("/auth/me")).json()
    shelf = (await client.post("/shelves", json={"name": BOB_SECRET})).json()["id"]
    thread = (await client.post("/threads", json={"title": BOB_SECRET})).json()["id"]
    key = (await client.post("/auth/keys", json={"label": BOB_SECRET})).json()["id"]
    session = (await client.get("/auth/sessions")).json()["sessions"][0]["id"]
    async with session_scope(db) as s:
        s.add(Message(thread_id=uuid.UUID(thread), role="user", content=BOB_SECRET))
        s.add(File(
            id="bobfile1", user_id=uuid.UUID(me["user_id"]), name=BOB_SECRET + ".txt",
            path="data/uploads/bobfile1.txt", size_bytes=1, status="ingested",
            shelf_id=uuid.UUID(shelf),
        ))
    job, trace = uuid.uuid4().hex[:12], uuid.uuid4().hex[:12]
    app.state.job_store.set(
        JobStatus(job_id=job, status="done", detail=BOB_SECRET, owner=me["tenant_id"])
    )
    app.state.trace_store.save(
        {"trace_id": trace, "owner": me["tenant_id"], "title": BOB_SECRET, "steps": []}
    )
    client.ids = {
        "user": me["user_id"], "tenant": me["tenant_id"], "shelf": shelf, "thread": thread,
        "key": key, "session": session, "file": "bobfile1", "job": job, "trace": trace,
    }
    yield client
    await client.aclose()


def _flat(routes):
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _flat(included.routes)
        elif getattr(route, "routes", None):
            yield from _flat(route.routes)
        else:
            yield route


def _plain_reads(app) -> list[str]:
    """Every GET endpoint with no id in its path, read off the app itself, so
    one added later is tested without anyone remembering to list it here."""
    return sorted({
        route.path for route in _flat(app.routes)
        if "GET" in (getattr(route, "methods", None) or ())
        and "{" not in route.path
        # Liveness probes, metrics and the API docs answer about the server.
        and route.path not in ("/health", "/ready", "/metrics", "/docs", "/redoc",
                               "/openapi.json", "/docs/oauth2-redirect")
    })


def _stable(body):
    """The body without the one field that moves on every request."""
    if isinstance(body, dict):
        return {k: _stable(v) for k, v in body.items() if k != "last_seen_at"}
    if isinstance(body, list):
        return [_stable(v) for v in body]
    return body


async def test_an_id_in_the_query_string_changes_nothing(app, alice, bob):
    """The `?id=5151` case, on every page's data, with made-up and real ids."""
    paths = _plain_reads(app)
    assert {"/auth/me", "/auth/limits", "/auth/sessions", "/auth/keys", "/threads",
            "/shelves", "/ingest/files"} <= set(paths)

    ids = bob.ids
    attempts = [
        {"id": "5151"},
        {"id": ids["user"]},
        {"user_id": ids["user"], "user": ids["user"], "account": ids["user"],
         "account_id": ids["user"], "tenant_id": ids["tenant"], "owner": ids["tenant"],
         "email": BOB},
    ]
    for path in paths:
        plain = await alice.get(path)
        for params in attempts:
            tried = await alice.get(path, params=params)
            assert tried.status_code == plain.status_code, (path, params)
            assert BOB_SECRET not in tried.text, (path, params)
            assert ids["user"] not in tried.text, (path, params)
            if plain.headers.get("content-type", "").startswith("application/json"):
                assert _stable(tried.json()) == _stable(plain.json()), (path, params)

    assert (await alice.get("/auth/me", params={"id": ids["user"]})).json()["email"] == ALICE


async def test_an_identity_header_changes_nothing_either(alice, bob):
    for name, value in (("X-User-Id", bob.ids["user"]), ("X-User-Id", bob.ids["tenant"])):
        r = await alice.get("/auth/me", headers={name: value})
        assert r.json()["email"] == ALICE


async def test_bobs_own_ids_open_nothing_for_alice(alice, bob):
    """The harder version: not a random number, but the exact id of something
    that exists. Always 404, so the answer does not even confirm it exists."""
    ids = bob.ids
    attempts = [
        ("GET", f"/threads/{ids['thread']}/messages", None),
        ("GET", f"/threads/{ids['thread']}/live", None),
        ("POST", f"/threads/{ids['thread']}/stop", None),
        ("PATCH", f"/threads/{ids['thread']}", {"title": "mine now"}),
        ("DELETE", f"/threads/{ids['thread']}", None),
        ("GET", f"/ingest/files?shelf_id={ids['shelf']}", None),
        ("DELETE", f"/ingest/files/{ids['file']}", None),
        ("GET", f"/ingest/{ids['job']}", None),
        ("GET", f"/ingest/{ids['job']}/events", None),
        ("GET", f"/trace/{ids['trace']}", None),
        ("PATCH", f"/shelves/{ids['shelf']}", {"name": "mine now"}),
        ("DELETE", f"/shelves/{ids['shelf']}", None),
        ("POST", "/threads", {"title": "x", "shelf_id": ids["shelf"]}),
        ("POST", "/query", {"question": "hi", "thread_id": ids["thread"]}),
        ("POST", "/query", {"question": "hi", "shelf_id": ids["shelf"]}),
        ("DELETE", f"/auth/keys/{ids['key']}", None),
        ("DELETE", f"/auth/sessions/{ids['session']}", None),
    ]
    for method, url, body in attempts:
        r = await alice.request(method, url, json=body)
        assert r.status_code == 404, (method, url, r.status_code, r.text[:200])
        assert BOB_SECRET not in r.text, (method, url)

    # And nothing of Bob's was touched on the way.
    assert (await bob.get("/auth/me")).json()["email"] == BOB
    messages = (await bob.get(f"/threads/{ids['thread']}/messages")).json()
    assert messages["thread"]["title"] == BOB_SECRET
    assert [m["content"] for m in messages["messages"]] == [BOB_SECRET]
    assert [f["file_id"] for f in (await bob.get("/ingest/files")).json()["files"]] == ["bobfile1"]
    assert [k["id"] for k in (await bob.get("/auth/keys")).json()["keys"]] == [ids["key"]]


async def test_a_user_cannot_reach_the_admin_view_of_anyone(alice, bob):
    """The one place an id in the URL does pick the account: admins only."""
    for url in ("/admin/users", f"/admin/users/{bob.ids['user']}",
                f"/admin/users/{bob.ids['user']}/graph"):
        assert (await alice.get(url)).status_code == 403, url
    r = await alice.post(f"/admin/users/{bob.ids['user']}/resend-verification")
    assert r.status_code == 403


async def test_signed_out_an_id_is_worth_nothing(app, bob):
    async with _browser(app) as nobody:
        for path in ("/auth/me", "/auth/limits", "/auth/sessions", "/auth/keys",
                     "/threads", "/shelves", "/ingest/files"):
            r = await nobody.get(path, params={"id": bob.ids["user"]})
            assert r.status_code == 401, path
