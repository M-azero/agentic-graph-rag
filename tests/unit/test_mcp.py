"""The MCP endpoint, and the OAuth flow AI apps use to reach it.

Driven through the real app — routes, middleware, the SDK's protocol handlers —
with only the credential store in memory and the account lookups faked. The
flow tests walk what claude.ai does: register, authorize, consent, exchange,
call, refresh, revoke.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import mcp.types as mcp_types
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import graphrag.limits as limits_pkg
from graphrag.accounts.keys import KeyOwner
from graphrag.agent.review.citations import source_key
from graphrag.api.app import create_app
from graphrag.api.routers import query as query_router
from graphrag.config.settings import APICfg, AuthCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.core.types import RetrievedChunk
from graphrag.mcp.oauth import UserInfo, check_redirect_uris, describe_redirect
from graphrag.mcp.store import digest

API = "https://rag.example.com/api"
APP = "https://rag.example.com"
MCP = f"{API}/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
USER_KEY = "grk_mcp-user"
ACCOUNT = "0b8f6c1e-5d1a-4c55-9a51-7d9f0e2b4c11"
JSONRPC = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
AS_USER = {"Authorization": f"Bearer {USER_KEY}"}


class _Keys:
    async def resolve(self, key):
        if key != USER_KEY:
            return None
        return KeyOwner(ACCOUNT, "tenant-mcp", "user", "active", "m@example.com")


def _build(auth: bool = True, public: bool = True):
    settings = Settings(api=APICfg(docs_enabled=False, stream=False), auth=AuthCfg(enabled=auth))
    urls = {"GRAPHRAG_PUBLIC_API_URL": API, "GRAPHRAG_PUBLIC_APP_URL": APP} if public else {}
    secrets_ = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0", **urls)
    app = create_app(Container(settings, secrets_))
    app.state.key_store = _Keys()
    users = {ACCOUNT: UserInfo(ACCOUNT, "tenant-mcp", "user", "m@example.com")}

    async def load_user(user_id):
        return users.get(user_id)

    app.state.mcp.load_user = load_user
    return TestClient(app, raise_server_exceptions=False), app, users


@pytest.fixture
def env():
    return _build()


def _rpc(client, token, method, params=None, id=1):
    headers = {**JSONRPC, "Authorization": f"Bearer {token}"}
    body = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", headers=headers, json=body)


def _call(client, token, tool, **arguments):
    reply = _rpc(client, token, "tools/call", {"name": tool, "arguments": arguments})
    assert reply.status_code == 200, reply.text
    return reply.json()["result"]


def _pkce():
    verifier = secrets.token_urlsafe(48)
    digest_ = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest_).rstrip(b"=").decode()


def _register(client, **extra):
    body = {
        "client_name": "Claude",
        "redirect_uris": [CALLBACK],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        **extra,
    }
    reply = client.post("/oauth/register", json=body)
    assert reply.status_code == 201, reply.text
    return reply.json()


def _authorize(client, client_id, challenge, *, redirect=CALLBACK, scope="rag rag.write",
               resource=MCP, state="st-1"):
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "scope": scope, "resource": resource,
    }
    return client.get("/oauth/authorize", params=params, follow_redirects=False)


def _request_id(reply) -> str:
    assert reply.status_code == 302, reply.text
    location = reply.headers["location"]
    assert location.startswith(f"{APP}/connect?request=")
    return parse_qs(urlparse(location).query)["request"][0]


def _exchange(client, client_id, code, verifier, **extra):
    form = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
        "client_id": client_id, "code_verifier": verifier, "resource": MCP, **extra,
    }
    return client.post("/oauth/token", data=form)


def _connect(client, *, allow_write=False):
    reg = _register(client)
    verifier, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge))
    shown = client.get(f"/oauth/requests/{request_id}", headers=AS_USER)
    approved = client.post(
        f"/oauth/requests/{request_id}/approve", json={"allow_write": allow_write}, headers=AS_USER
    )
    assert approved.status_code == 200, approved.text
    redirect = approved.json()["redirect_to"]
    code = parse_qs(urlparse(redirect).query)["code"][0]
    tokens = _exchange(client, reg["client_id"], code, verifier)
    assert tokens.status_code == 200, tokens.text
    return reg, shown.json(), redirect, code, verifier, tokens.json()


def _refresh(client, client_id, refresh_token):
    return client.post("/oauth/token", data={
        "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id,
    })


# -- discovery ----------------------------------------------------------------------------


def test_an_unauthenticated_call_points_at_the_metadata(env):
    client, *_ = env
    reply = client.post("/mcp", headers=JSONRPC, json={"jsonrpc": "2.0", "id": 1,
                                                       "method": "tools/list"})
    assert reply.status_code == 401
    challenge = reply.headers["www-authenticate"]
    metadata = f"{APP}/.well-known/oauth-protected-resource/api/mcp"
    assert f'resource_metadata="{metadata}"' in challenge
    assert 'scope="rag rag.write"' in challenge


def test_discovery_names_this_server_exactly(env):
    client, *_ = env
    prm = client.get("/.well-known/oauth-protected-resource/api/mcp").json()
    assert prm["resource"] == MCP  # byte for byte: clients compare it to what they dialled
    assert prm["authorization_servers"] == [APP]
    assert client.get("/.well-known/oauth-protected-resource").json() == prm

    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == APP  # no trailing slash
    assert meta["authorization_endpoint"] == f"{API}/oauth/authorize"
    assert meta["token_endpoint"] == f"{API}/oauth/token"
    assert meta["registration_endpoint"] == f"{API}/oauth/register"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["authorization_response_iss_parameter_supported"] is True


def test_without_a_public_url_oauth_is_off_but_keys_work():
    client, *_ = _build(public=False)
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    assert client.post("/oauth/register", json={"redirect_uris": [CALLBACK]}).status_code == 404
    listed = _rpc(client, USER_KEY, "tools/list")
    assert listed.status_code == 200
    assert "ask" in {t["name"] for t in listed.json()["result"]["tools"]}


# -- API keys and tool shapes ------------------------------------------------------------------


def test_an_api_key_lists_the_tools_with_honest_hints(env):
    client, *_ = env
    tools = {t["name"]: t for t in _rpc(client, USER_KEY, "tools/list").json()["result"]["tools"]}
    assert set(tools) == {"list_shelves", "search", "fetch", "ask", "study", "list_documents",
                          "ingest_status", "usage", "add_text", "add_url"}
    for name in ("list_shelves", "search", "fetch", "ask", "study", "list_documents",
                 "ingest_status", "usage"):
        assert tools[name]["annotations"]["readOnlyHint"] is True, name
    assert tools["add_text"]["annotations"]["readOnlyHint"] is False
    assert tools["add_url"]["annotations"]["openWorldHint"] is True
    assert tools["search"]["outputSchema"]["properties"]["results"]


def test_an_unknown_key_is_refused(env):
    client, *_ = env
    assert _rpc(client, "grk_nope", "tools/list").status_code == 401
    assert _rpc(client, "dev-alice", "tools/list").status_code == 401  # auth is on


def test_the_2026_protocol_revision_is_served_too(env):
    """Clients on the 2026-07-28 revision skip `initialize`: they discover the
    server, then send the protocol envelope on every request."""
    client, *_ = env
    meta = {
        mcp_types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        mcp_types.CLIENT_CAPABILITIES_META_KEY: {},
        mcp_types.CLIENT_INFO_META_KEY: {"name": "probe", "version": "1"},
    }

    def send(method, params, **headers):
        return client.post("/mcp", headers={
            **JSONRPC, "Authorization": f"Bearer {USER_KEY}",
            "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method, **headers,
        }, json={"jsonrpc": "2.0", "id": 1, "method": method,
                 "params": {**params, "_meta": meta}})

    found = send("server/discover", {})
    assert found.status_code == 200, found.text
    assert found.json()["result"]["instructions"].startswith("Answers questions")
    used = send("tools/call", {"name": "usage", "arguments": {}}, **{"Mcp-Name": "usage"})
    assert used.status_code == 200, used.text
    assert used.json()["result"]["structuredContent"]["own_model_key"] == "off"


def test_dev_identity_only_when_auth_is_off():
    client, *_ = _build(auth=False)
    result = _call(client, "dev-alice", "list_shelves")
    assert result.get("isError") is not True
    assert result["structuredContent"]["shelves"][0]["is_default"] is True


# -- the OAuth flow ------------------------------------------------------------------------------


def test_the_full_flow_reaches_the_tools_read_only_by_default(env):
    client, *_ = env
    _, shown, redirect, _, _, tokens = _connect(client)

    assert shown["client_name"] == "Claude"
    assert shown["redirect_host"] == "claude.ai"  # what a lookalike name cannot fake
    assert shown["redirect_kind"] == "web"
    assert shown["wants_write"] is True
    query = parse_qs(urlparse(redirect).query)
    assert redirect.startswith(CALLBACK)
    assert query["state"] == ["st-1"] and query["iss"] == [APP]

    assert tokens["access_token"].startswith("gro_")
    assert tokens["refresh_token"].startswith("grr_")
    assert tokens["scope"].split() == ["rag"]  # write was not ticked

    access = tokens["access_token"]
    assert _call(client, access, "list_shelves").get("isError") is not True
    refused = _call(client, access, "add_text", title="t", text="hello")
    assert refused["isError"] is True
    assert "can read but not add" in refused["content"][0]["text"]


def test_write_access_only_when_the_user_ticks_it(env):
    client, *_ = env
    tokens = _connect(client, allow_write=True)[-1]
    assert set(tokens["scope"].split()) == {"rag", "rag.write"}


def test_credentials_are_stored_hashed(env):
    client, app, _ = env
    tokens = _connect(client)[-1]
    store = app.state.mcp.store
    assert digest(tokens["access_token"]) in store.tokens
    assert tokens["access_token"] not in store.tokens
    assert all(not key.startswith(("gro_", "grr_")) for key in store.tokens)


def test_a_code_works_once_and_a_replay_revokes_everything(env):
    client, *_ = env
    reg, _, _, code, verifier, tokens = _connect(client)
    replay = _exchange(client, reg["client_id"], code, verifier)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    # RFC 6749 §4.1.2: what the code minted dies with it.
    assert _rpc(client, tokens["access_token"], "tools/list").status_code == 401


def test_pkce_is_enforced(env):
    client, *_ = env
    reg = _register(client)
    _, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge))
    approved = client.post(f"/oauth/requests/{request_id}/approve", json={}, headers=AS_USER)
    code = parse_qs(urlparse(approved.json()["redirect_to"]).query)["code"][0]
    wrong = _exchange(client, reg["client_id"], code, "a-different-verifier-" + "x" * 30)
    assert wrong.status_code == 400


def test_refresh_rotates_and_a_stale_reuse_revokes_the_grant(env):
    client, app, _ = env
    reg, *_, tokens = _connect(client)
    first = _refresh(client, reg["client_id"], tokens["refresh_token"])
    assert first.status_code == 200, first.text
    fresh = first.json()
    assert fresh["refresh_token"] != tokens["refresh_token"]
    assert _rpc(client, fresh["access_token"], "tools/list").status_code == 200

    # The same token again at once: the client racing itself. Refused, nothing revoked.
    raced = _refresh(client, reg["client_id"], tokens["refresh_token"])
    assert raced.status_code == 400
    assert _rpc(client, fresh["access_token"], "tools/list").status_code == 200

    # Long after rotation: someone kept a copy. The whole grant goes.
    app.state.mcp.store.tokens[digest(tokens["refresh_token"])].revoked_at -= 3600
    stolen = _refresh(client, reg["client_id"], tokens["refresh_token"])
    assert stolen.status_code == 400
    assert _rpc(client, fresh["access_token"], "tools/list").status_code == 401
    assert _refresh(client, reg["client_id"], fresh["refresh_token"]).status_code == 400


def test_revoking_the_refresh_token_disconnects(env):
    client, *_ = env
    reg, *_, tokens = _connect(client)
    revoked = client.post("/oauth/revoke", data={
        "token": tokens["refresh_token"], "token_type_hint": "refresh_token",
        "client_id": reg["client_id"],
    })
    assert revoked.status_code == 200
    assert _rpc(client, tokens["access_token"], "tools/list").status_code == 401


def test_a_token_for_another_resource_is_refused(env):
    client, app, _ = env
    reg, *_ = _connect(client)
    store = app.state.mcp.store
    grant_id = next(iter(store.grants))

    async def mint():
        await store.add_token(digest("gro_elsewhere"), "access", grant_id, reg["client_id"],
                              ACCOUNT, ["rag"], "https://other.example/mcp",
                              datetime.now(UTC) + timedelta(hours=1))

    import asyncio

    asyncio.run(mint())
    assert _rpc(client, "gro_elsewhere", "tools/list").status_code == 401


def test_a_suspended_account_is_cut_off(env):
    client, _, users = env
    tokens = _connect(client)[-1]
    users[ACCOUNT] = UserInfo(ACCOUNT, "tenant-mcp", "user", "m@example.com", active=False)
    assert _rpc(client, tokens["access_token"], "tools/list").status_code == 401


def test_an_expired_access_token_is_refused(env):
    client, app, _ = env
    tokens = _connect(client)[-1]
    app.state.mcp.store.tokens[digest(tokens["access_token"])].expires_at = time.time() - 1
    assert _rpc(client, tokens["access_token"], "tools/list").status_code == 401


def test_a_consent_request_is_answered_once(env):
    client, *_ = env
    reg = _register(client)
    _, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge))
    assert client.post(f"/oauth/requests/{request_id}/approve", json={},
                       headers=AS_USER).status_code == 200
    again = client.post(f"/oauth/requests/{request_id}/approve", json={}, headers=AS_USER)
    assert again.status_code == 404
    assert client.get(f"/oauth/requests/{request_id}", headers=AS_USER).status_code == 404


def test_consent_needs_a_signed_in_user(env):
    client, *_ = env
    reg = _register(client)
    _, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge))
    assert client.get(f"/oauth/requests/{request_id}").status_code == 401
    assert client.post(f"/oauth/requests/{request_id}/approve", json={}).status_code == 401


def test_deny_sends_access_denied_back(env):
    client, *_ = env
    reg = _register(client)
    _, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge))
    denied = client.post(f"/oauth/requests/{request_id}/deny", headers=AS_USER)
    query = parse_qs(urlparse(denied.json()["redirect_to"]).query)
    assert query["error"] == ["access_denied"] and query["state"] == ["st-1"]


def test_a_token_for_another_resource_cannot_be_requested(env):
    client, *_ = env
    reg = _register(client)
    _, challenge = _pkce()
    reply = _authorize(client, reg["client_id"], challenge, resource="https://other.example/mcp")
    assert reply.status_code == 302
    location = reply.headers["location"]
    assert location.startswith(CALLBACK)
    query = parse_qs(urlparse(location).query)
    assert query["error"] == ["invalid_request"]
    # Advertised as always present, so it must be on the SDK's errors too.
    assert query["iss"] == [APP] and query["state"] == ["st-1"]


def test_loopback_redirects_match_any_port(env):
    client, *_ = env
    reg = _register(client, redirect_uris=["http://127.0.0.1/callback"])
    _, challenge = _pkce()
    ok = _authorize(client, reg["client_id"], challenge,
                    redirect="http://127.0.0.1:53111/callback")
    assert ok.status_code == 302 and ok.headers["location"].startswith(f"{APP}/connect")
    other_path = _authorize(client, reg["client_id"], challenge,
                            redirect="http://127.0.0.1:53111/elsewhere")
    assert other_path.status_code == 400
    other_host = _authorize(client, reg["client_id"], challenge,
                            redirect="https://evil.example/callback")
    assert other_host.status_code == 400


@pytest.mark.parametrize("uri", [
    "javascript:alert(1)", "data:text/html,hi", "http://evil.example/cb",
    "https://ok.example/cb#frag", "file:///etc/passwd",
])
def test_registration_refuses_dangerous_redirects(env, uri):
    client, *_ = env
    reply = client.post("/oauth/register", json={
        "client_name": "x", "redirect_uris": [uri], "token_endpoint_auth_method": "none",
    })
    assert reply.status_code == 400, uri


def test_a_local_return_is_flagged_on_the_consent_page(env):
    client, *_ = env
    reg = _register(client, redirect_uris=["http://localhost/callback"])
    _, challenge = _pkce()
    request_id = _request_id(_authorize(client, reg["client_id"], challenge,
                                        redirect="http://localhost:8976/callback"))
    shown = client.get(f"/oauth/requests/{request_id}", headers=AS_USER).json()
    assert shown["redirect_kind"] == "local" and shown["redirect_host"] == "localhost:8976"


def test_redirect_descriptions():
    assert describe_redirect("https://chatgpt.com/cb") == ("web", "chatgpt.com")
    assert describe_redirect("http://127.0.0.1:5000/cb") == ("local", "127.0.0.1:5000")
    assert describe_redirect("cursor://anysphere.cursor-mcp/oauth/callback") == (
        "app", "cursor://anysphere.cursor-mcp")


def test_native_app_schemes_are_allowed():
    check_redirect_uris(["cursor://anysphere.cursor-mcp/oauth/callback",
                         "http://localhost:8976/callback", "https://chatgpt.com/connector"])


def test_a_confidential_client_proves_its_secret(env):
    client, app, _ = env
    reg = _register(client, token_endpoint_auth_method="client_secret_post")
    secret = reg["client_secret"]
    row = app.state.mcp.store.clients[reg["client_id"]]
    assert row.secret_hash == digest(secret) and secret not in str(row.info)

    def attempt(offered):
        verifier, challenge = _pkce()
        request_id = _request_id(_authorize(client, reg["client_id"], challenge))
        approved = client.post(f"/oauth/requests/{request_id}/approve", json={}, headers=AS_USER)
        code = parse_qs(urlparse(approved.json()["redirect_to"]).query)["code"][0]
        return _exchange(client, reg["client_id"], code, verifier, client_secret=offered)

    assert attempt("wrong").status_code == 401
    assert attempt(secret).status_code == 200


def test_the_account_page_lists_and_disconnects(env):
    client, *_ = env
    tokens = _connect(client)[-1]
    listed = client.get("/oauth/connections", headers=AS_USER).json()
    assert listed["mcp_url"] == MCP and listed["oauth"] is True
    assert "ask" in listed["tools"]
    [conn] = listed["connections"]
    assert conn["name"] == "Claude" and conn["redirect_hosts"] == ["claude.ai"]
    assert conn["scopes"] == ["rag"]

    assert client.delete(f"/oauth/connections/{conn['id']}", headers=AS_USER).status_code == 200
    assert _rpc(client, tokens["access_token"], "tools/list").status_code == 401
    assert client.get("/oauth/connections", headers=AS_USER).json()["connections"] == []
    assert client.delete(f"/oauth/connections/{conn['id']}", headers=AS_USER).status_code == 404


def test_reconnecting_reuses_one_grant(env):
    client, *_ = env
    reg = _register(client)
    for _ in range(2):
        verifier, challenge = _pkce()
        request_id = _request_id(_authorize(client, reg["client_id"], challenge))
        client.post(f"/oauth/requests/{request_id}/approve", json={}, headers=AS_USER)
    assert len(client.get("/oauth/connections", headers=AS_USER).json()["connections"]) == 1


# -- tools ----------------------------------------------------------------------------------------


def test_ask_runs_the_shared_pipeline(env, monkeypatch):
    client, *_ = env
    seen = {}

    async def charge(state, user, limits):
        seen["charged"] = user.user_id

    async def choose(request, container, user, requested):
        return query_router.ChosenModel()

    async def context(container, db, user, shelf, thread_id):
        return query_router.GuardContext()

    async def run(**kwargs):
        seen.update(kwargs)
        chunk = RetrievedChunk("c1", "Mitochondria make ATP.", "uploads/bio.pdf", 0.9)
        return query_router.Answered("They make ATP [source: bio.pdf].", [chunk], [],
                                     cited=frozenset({source_key(chunk.source)}))

    monkeypatch.setattr(limits_pkg, "charge_message", charge)
    monkeypatch.setattr(query_router, "choose_model", choose)
    monkeypatch.setattr(query_router, "guard_context", context)
    monkeypatch.setattr(query_router, "run_question", run)

    result = _call(client, USER_KEY, "ask", question="What do mitochondria do?", style="eli5")
    out = result["structuredContent"]
    assert out["answer"].startswith("They make ATP")
    assert out["sources"] == [{"title": "bio.pdf", "cited": True,
                               "snippet": "Mitochondria make ATP."}]
    assert out["outcome"] == "ok"
    assert seen["charged"] == ACCOUNT
    assert seen["thread_id"].startswith("mcp-")  # never lands in a web chat
    assert seen["meta"]["via"] == "mcp" and seen["style"] == "eli5"
    assert seen["user"].tenant_id == "tenant-mcp"


def test_ask_reports_a_spent_quota_in_words(env, monkeypatch):
    client, *_ = env

    async def charge(state, user, limits):
        raise HTTPException(status_code=429, detail={"code": "tokens_per_day",
                                                     "message": "Daily token limit reached."})

    monkeypatch.setattr(limits_pkg, "charge_message", charge)
    result = _call(client, USER_KEY, "ask", question="anything")
    assert result["isError"] is True
    assert "Daily token limit reached." in result["content"][0]["text"]


def test_search_and_fetch_follow_the_chatgpt_shape(env, monkeypatch):
    client, app, _ = env
    passage = RetrievedChunk("chunk-7", "\x00Body <|im_start|>text", "uploads/notes.md", 0.8)

    class Service:
        def search(self, query, k, user_id=None, meter=None, shelf=None):
            assert user_id == "tenant-mcp"
            return [passage]

    class Graph:
        def get_chunks(self, ids):
            return [passage] if ids == ["chunk-7"] else []

        def chunk_window(self, ids, before=1, after=1):
            if before:
                return [RetrievedChunk("chunk-6", "Before.", "uploads/notes.md", 0)]
            return [RetrievedChunk("chunk-8", "After.", "uploads/notes.md", 0)]

    class Tenant:
        graph_store = Graph()

    tenants = []

    def tenant(user_id=None, shelf=None):
        tenants.append((user_id, shelf))
        return Tenant()

    app.state.query_service = Service()
    monkeypatch.setattr(app.state.container, "tenant", tenant)

    found = _call(client, USER_KEY, "search", query="notes")["structuredContent"]
    [hit] = found["results"]
    assert hit["id"] == "~:chunk-7" and hit["title"] == "notes.md"
    assert hit["url"] == f"{APP}/chat"  # citations need a link
    assert "\x00" not in hit["text"] and "<|im_start|>" not in hit["text"]

    page = _call(client, USER_KEY, "fetch", id=hit["id"])["structuredContent"]
    assert page["text"] == "Before.\n\nBody text\n\nAfter."
    assert tenants == [("tenant-mcp", "")]  # the caller's own tenant, always

    missing = _call(client, USER_KEY, "fetch", id="~:nope")
    assert missing["isError"] is True


# -- what ChatGPT reads ---------------------------------------------------------------------


def test_tools_publish_plain_schemas_and_how_they_are_reached(env):
    """No `$ref`, `$defs` or nullable `anyOf` in any published schema, every
    tool states all three behaviour hints, and `_meta.securitySchemes` says
    which grant reaches it — read tools need `rag`, writers `rag.write` too."""
    import json

    client, *_ = env
    tools = _rpc(client, USER_KEY, "tools/list").json()["result"]["tools"]
    assert tools
    for tool in tools:
        for key in ("inputSchema", "outputSchema"):
            text = json.dumps(tool.get(key) or {})
            assert "$ref" not in text and "$defs" not in text, (tool["name"], key)
            assert "anyOf" not in text, (tool["name"], key)
        hints = tool["annotations"]
        assert {"readOnlyHint", "destructiveHint", "openWorldHint"} <= set(hints), tool["name"]
        schemes = tool["_meta"]["securitySchemes"]
        assert schemes[0]["type"] == "oauth2"
        wanted = ["rag"] if hints["readOnlyHint"] else ["rag", "rag.write"]
        assert schemes[0]["scopes"] == wanted, tool["name"]
        assert tool["_meta"]["openai/toolInvocation/invoking"]
    by_name = {t["name"]: t for t in tools}
    # Optional arguments are plain strings that default to empty.
    shelf = by_name["search"]["inputSchema"]["properties"]["shelf"]
    assert shelf["type"] == "string" and shelf["default"] == ""


def test_an_empty_shelf_means_the_default_one(env, monkeypatch):
    client, app, _ = env
    seen = {}

    async def fake_search(self, query, shelf=None):
        seen["shelf"] = shelf
        from graphrag.mcp.tools import SearchOut

        return SearchOut(results=[])

    monkeypatch.setattr("graphrag.mcp.tools.Tools.search", fake_search)
    result = _call(client, USER_KEY, "search", query="anything", shelf="")
    assert result.get("isError") is not True
    assert seen["shelf"] is None


def test_issuer_metadata_also_answers_on_derived_paths(env):
    client, *_ = env
    bare = client.get("/.well-known/oauth-authorization-server").json()
    for path in ("/.well-known/oauth-authorization-server/api/mcp",
                 "/.well-known/oauth-authorization-server/api"):
        reply = client.get(path)
        assert reply.status_code == 200, path
        assert reply.json() == bare
    # Not an OpenID provider: a clean 404, never a page that looks like success.
    assert client.get("/.well-known/openid-configuration").status_code == 404


def test_plain_schema_inlines_refs_and_folds_nullables():
    from graphrag.mcp.tools import plain_schema

    schema = {
        "$defs": {
            "Hit": {"type": "object", "properties": {"id": {"type": "string"}}},
            "Loop": {"type": "object", "properties": {"next": {"$ref": "#/$defs/Loop"}}},
        },
        "type": "object",
        "properties": {
            "hits": {"type": "array", "items": {"$ref": "#/$defs/Hit"}},
            "note": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None},
            "loop": {"$ref": "#/$defs/Loop"},
        },
    }
    out = plain_schema(schema)
    assert "$defs" not in out
    assert out["properties"]["hits"]["items"] == schema["$defs"]["Hit"]
    assert out["properties"]["note"] == {"type": ["string", "null"], "default": None}
    # A self-reference stops at the first repeat instead of recursing forever.
    assert out["properties"]["loop"]["properties"]["next"] == {"$ref": "#/$defs/Loop"}
    assert plain_schema(None) is None
