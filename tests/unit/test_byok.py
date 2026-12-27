"""Bring your own model key: stored safely, used only where it should be, and
billed to the right party.

The properties that matter, each pinned here:

- the key is encrypted, bound to its owner, and never returned by the API;
- moving a saved key to a different endpoint needs the key again;
- the HTTP client cannot be aimed at this server's own network, by any route;
- tokens spent on the user's key are shown to them and never charged to the
  deployment's quota — and the deployment's own spend is still charged;
- an exhausted quota does not lock out a user who pays their own way;
- a failing provider is reported in the user's terms, never silently retried on
  the deployment's models.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from graphrag.accounts import KeyOwner
from graphrag.api.app import create_app
from graphrag.api.routers import query as query_router
from graphrag.byok import ByokError, ByokService, describe_failure
from graphrag.byok import service as byok_mod
from graphrag.byok.service import ActiveKey, KeyCheck, clean_base_url, clean_key, clean_model
from graphrag.config.settings import APICfg, AuthCfg, ByokCfg, RetrievalCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.core.safehttp import BlockedAddressError, public_async_client, public_client
from graphrag.core.secretbox import SecretBox, SecretBoxError
from graphrag.core.types import QueryResult, RetrievedChunk
from graphrag.db.models import UserLLMKey
from graphrag.usage import BYOK_TAG, TokenMeter

ACCOUNT = "55555555-5555-5555-5555-555555555555"
OTHER = "66666666-6666-6666-6666-666666666666"
USER_KEY = "grk_byok-user"
PROVIDER_KEY = "sk-test-0123456789abcdefWXYZ"  # made up  gitleaks:allow


# -- the box ------------------------------------------------------------------------


def test_sealed_keys_round_trip_and_stay_bound_to_their_owner():
    box = SecretBox([b"k" * 32])
    token = box.seal(PROVIDER_KEY, owner="byok:a")

    assert PROVIDER_KEY not in token
    assert box.open(token, owner="byok:a") == PROVIDER_KEY
    # Copied into another user's row, it does not decrypt there.
    with pytest.raises(SecretBoxError):
        box.open(token, owner="byok:b")


def test_a_tampered_token_fails_without_saying_why():
    box = SecretBox([b"k" * 32])
    token = box.seal(PROVIDER_KEY, owner="o")
    version, kid, body = token.split(".", 2)
    # Flip a character in the middle, where all six bits are data. Near the
    # end the body can be padded ("...c="), and a padded group's last data
    # character has bits the decoder throws away: flipping "C" to "A" there
    # changed nothing, so about 1 run in 20 "tampered" an identical token and
    # rightly failed to fail.
    mid = len(body) // 2
    flipped = body[:mid] + ("A" if body[mid] != "A" else "B") + body[mid + 1 :]
    with pytest.raises(SecretBoxError, match="failed authentication"):
        box.open(f"{version}.{kid}.{flipped}", owner="o")


def test_rotation_reads_old_values_and_writes_with_the_new_key():
    old, new = SecretBox.generate_key(), SecretBox.generate_key()
    sealed_before = SecretBox.from_setting(old).seal(PROVIDER_KEY, owner="o")

    rotated = SecretBox.from_setting(f"{new},{old}")
    assert rotated.open(sealed_before, owner="o") == PROVIDER_KEY
    assert rotated.needs_reseal(sealed_before)
    assert not rotated.needs_reseal(rotated.seal(PROVIDER_KEY, owner="o"))

    with pytest.raises(SecretBoxError, match="no longer configured"):
        SecretBox.from_setting(new).open(sealed_before, owner="o")


def test_no_setting_means_no_box_and_a_bad_one_is_an_error():
    assert SecretBox.from_setting(None) is None
    assert SecretBox.from_setting("  ") is None
    with pytest.raises(SecretBoxError):
        SecretBox.from_setting("too-short")


# -- the network guard ---------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://127.0.0.1:9/v1", "http://localhost:9/v1"])
async def test_the_client_will_not_connect_to_this_machine(url):
    async with public_async_client() as client:
        with pytest.raises(httpx.ConnectError, match="private or reserved"):
            await client.get(url)


def test_the_sync_client_has_the_same_guard():
    with public_client() as client, pytest.raises(httpx.ConnectError, match="private"):
        client.get("http://127.0.0.1:9/")


async def test_development_can_opt_in_to_local_endpoints():
    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with public_async_client(allow_private=True) as client:
            r = await client.get(f"http://127.0.0.1:{port}/")
        assert r.text == "ok"
    finally:
        server.close()
        await server.wait_closed()


async def test_redirects_are_not_followed():
    async with public_async_client() as client:
        assert client.follow_redirects is False
        assert client._trust_env is False


# -- input checks ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, message",
    [
        ("http://api.example.com/v1", "https"),
        ("https://user:pw@api.example.com/v1", "key field"),
        ("https://api.example.com/v1?key=abc", "query"),
        ("", "base URL"),
    ],
)
def test_base_urls_are_checked(url, message):
    with pytest.raises(ByokError, match=message):
        clean_base_url(url, allow_private=False)


def test_development_may_use_plain_http():
    assert clean_base_url("http://localhost:1234/v1", allow_private=True)


@pytest.mark.parametrize("model", ["", "has space", "x" * 250, "../etc"])
def test_bad_model_ids_are_refused(model):
    with pytest.raises(ByokError):
        clean_model(model)


def test_real_model_ids_pass():
    for model in ("deepseek-ai/DeepSeek-V4-Flash", "openai/gpt-oss-120b:free", "claude-sonnet-5-6"):
        assert clean_model(model) == model


@pytest.mark.parametrize("key", ["short", "has space inside-0123456", "ключ-0123456789"])
def test_things_that_are_not_keys_are_refused(key):
    with pytest.raises(ByokError):
        clean_key(key)


# -- provider failures in the user's terms ---------------------------------------------


def _status_error(cls, status: int):
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    return cls("boom", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize(
    "exc, words",
    [
        (_status_error(openai.AuthenticationError, 401), "rejected the API key"),
        (_status_error(openai.APIStatusError, 402), "out of credit"),
        (_status_error(openai.NotFoundError, 404), "doesn't know that model"),
        (_status_error(openai.RateLimitError, 429), "rate-limiting"),
    ],
)
def test_failures_are_explained(exc, words):
    assert words in describe_failure(exc)


def test_a_blocked_endpoint_is_named_as_such():
    try:
        try:
            raise BlockedAddressError("x resolves to a private or reserved address")
        except BlockedAddressError as inner:
            raise openai.APIConnectionError(request=httpx.Request("POST", "https://x")) from inner
    except openai.APIConnectionError as exc:
        assert "private address" in describe_failure(exc)


def test_an_echoed_key_never_reaches_the_message():
    exc = _status_error(openai.BadRequestError, 400)
    exc.message = f"invalid request for key {PROVIDER_KEY}"
    assert PROVIDER_KEY not in describe_failure(exc)


# -- the meter's two buckets ---------------------------------------------------------------


def _result(input_tokens: int, output_tokens: int) -> LLMResult:
    message = AIMessage(
        content="ok",
        usage_metadata={"input_tokens": input_tokens, "output_tokens": output_tokens,
                        "total_tokens": input_tokens + output_tokens},
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


async def _call(meter: TokenMeter, tokens: tuple[int, int], *, byok: bool) -> None:
    tags = [BYOK_TAG] if byok else []
    await meter.on_chat_model_start({}, [[HumanMessage(content="q " * 50)]], tags=tags)
    await meter.on_llm_end(_result(*tokens), tags=tags)


async def test_the_meter_splits_own_key_spend_from_ours():
    meter = TokenMeter()
    await _call(meter, (1000, 200), byok=True)   # the agent, on the user's key
    await _call(meter, (300, 5), byok=False)     # a rerank, on ours

    assert meter.totals == (1300, 205)
    assert meter.byok_totals == (1000, 200)
    assert meter.own_totals == (300, 5)
    assert meter.byok_calls == 1


async def test_a_run_without_an_own_key_is_unchanged():
    meter = TokenMeter()
    await _call(meter, (400, 40), byok=False)
    assert meter.own_totals == meter.totals == (400, 40)
    assert meter.byok_totals == (0, 0)


# -- the service, over an in-memory table ---------------------------------------------------


class _FakeSession:
    def __init__(self, rows: dict):
        self.rows = rows

    async def get(self, model, key):
        return self.rows.get(key)

    def add(self, row):
        self.rows[row.user_id] = row

    async def delete(self, row):
        self.rows.pop(row.user_id, None)


@pytest.fixture
def table(monkeypatch) -> dict:
    rows: dict = {}

    @asynccontextmanager
    async def scope(factory):
        yield _FakeSession(rows)

    monkeypatch.setattr(byok_mod, "session_scope", scope)
    monkeypatch.setattr(byok_mod, "assert_public_url", lambda url: None)
    return rows


def _service(**cfg) -> ByokService:
    return ByokService(object(), SecretBox([b"s" * 32]), ByokCfg(**cfg))


async def test_saving_encrypts_and_shows_only_a_hint(table):
    svc = _service()
    key = await svc.candidate(ACCOUNT, provider="deepinfra", base_url=None,
                              model="deepseek-ai/DeepSeek-V4-Flash", api_key=PROVIDER_KEY)
    view = await svc.save(key)

    row: UserLLMKey = table[uuid.UUID(ACCOUNT)]
    assert PROVIDER_KEY not in row.key_ciphertext
    assert row.base_url == "https://api.deepinfra.com/v1/openai"
    assert view.key_hint == "WXYZ" and not hasattr(view, "api_key")

    active = await svc.active(ACCOUNT)
    assert active.api_key == PROVIDER_KEY
    assert PROVIDER_KEY not in repr(active)


async def test_moving_a_saved_key_needs_the_key(table):
    svc = _service()
    await svc.save(await svc.candidate(ACCOUNT, provider="openai", base_url=None,
                                       model="gpt-5.1", api_key=PROVIDER_KEY))

    # Same destination, new model: the saved key may be reused.
    same = await svc.candidate(ACCOUNT, provider="openai", base_url=None,
                               model="gpt-5.1-mini", api_key=None)
    assert same.api_key == PROVIDER_KEY

    # A different destination without the key is how a saved key gets stolen.
    with pytest.raises(ByokError, match="needs the key again") as caught:
        await svc.candidate(ACCOUNT, provider=CUSTOM_ID, base_url="https://evil.example/v1",
                            model="gpt-5.1", api_key=None)
    assert caught.value.code == "byok_key_required"


CUSTOM_ID = "custom"


async def test_a_key_is_bound_to_its_row(table):
    svc = _service()
    await svc.save(await svc.candidate(ACCOUNT, provider="openai", base_url=None,
                                       model="gpt-5.1", api_key=PROVIDER_KEY))
    await svc.save(await svc.candidate(OTHER, provider="openai", base_url=None,
                                       model="gpt-5.1", api_key="sk-other-key-000000"))
    # Someone with write access to the table copies one ciphertext over another.
    table[uuid.UUID(OTHER)].key_ciphertext = table[uuid.UUID(ACCOUNT)].key_ciphertext
    svc.forget()

    with pytest.raises(byok_mod.ByokProviderError, match="can't be read"):
        await svc.active(OTHER)


async def test_switching_off_and_deleting(table):
    svc = _service()
    await svc.save(await svc.candidate(ACCOUNT, provider="openai", base_url=None,
                                       model="gpt-5.1", api_key=PROVIDER_KEY))
    assert await svc.is_active(ACCOUNT)

    await svc.set_enabled(ACCOUNT, False)
    assert not await svc.is_active(ACCOUNT)
    assert await svc.active(ACCOUNT) is None

    assert await svc.delete(ACCOUNT)
    assert await svc.view(ACCOUNT) is None
    assert not await svc.delete(ACCOUNT)


async def test_no_encryption_key_means_no_feature(table):
    svc = ByokService(object(), None, ByokCfg())
    assert not svc.available and "GRAPHRAG_SECRETS_KEY" in svc.unavailable_reason
    assert await svc.active(ACCOUNT) is None
    with pytest.raises(ByokError) as caught:
        await svc.candidate(ACCOUNT, provider="openai", base_url=None,
                            model="gpt-5.1", api_key=PROVIDER_KEY)
    assert caught.value.status == 503


def test_the_chat_client_is_reused_and_tagged(table):
    svc = _service()
    key = ActiveKey(ACCOUNT, "openai", "https://api.openai.com/v1", "gpt-5.1", PROVIDER_KEY)
    first, second = svc.chat_model(key), svc.chat_model(key)
    assert first is second
    assert BYOK_TAG in first.tags


# -- through the API ----------------------------------------------------------------------


class _FakeKeyStore:
    available = True

    async def resolve(self, key):
        if key != USER_KEY:
            return None
        return KeyOwner(ACCOUNT, "tenant-byok", "user", "active", "b@example.com")


class _AgentService:
    """Answers on whatever model it is handed, spending through the meter the
    way a real run does: the agent on the given model, a rerank on ours."""

    review_enabled = False

    def __init__(self, fail_with: Exception | None = None):
        self.models: list = []
        self.fail_with = fail_with

    def search(self, query, k=8, user_id=None, meter=None, shelf=None):
        return [RetrievedChunk(chunk_id="c1", text="x", source="doc.md", score=0.9,
                               retriever="vector", metadata={"rerank_calibrated": True})]

    async def aanswer(self, question, meter=None, model=None, **kwargs):
        self.models.append(model)
        if self.fail_with is not None:
            raise self.fail_with
        own = model is not None and BYOK_TAG in (getattr(model, "tags", None) or [])
        await _call(meter, (2000, 300), byok=own)
        await _call(meter, (100, 2), byok=False)
        tokens_in, tokens_out = meter.totals
        return QueryResult(answer="An answer [source: doc.md]", sources=[], tool_calls=[],
                           source_labels=[], input_tokens=tokens_in, output_tokens=tokens_out)


@pytest.fixture
def api(monkeypatch, table):
    ours: list[dict] = []
    theirs: list[dict] = []

    async def capture_ours(recorder, redis_client, **kwargs):
        ours.append(kwargs)

    async def capture_theirs(recorder, **kwargs):
        theirs.append(kwargs)

    async def fake_test(self, key):
        return KeyCheck(True, 12, f"Connected to {key.model} in 12 ms.")

    monkeypatch.setattr(query_router, "record_answer_tokens", capture_ours)
    monkeypatch.setattr(query_router, "record_byok_tokens", capture_theirs)
    monkeypatch.setattr(ByokService, "test", fake_test)

    settings = Settings(
        api=APICfg(docs_enabled=False, stream=False),
        auth=AuthCfg(enabled=True),
        retrieval=RetrievalCfg(min_relevance=0.3),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0",
                      GRAPHRAG_SECRETS_KEY=SecretBox.generate_key())
    app = create_app(Container(settings, secrets))
    app.state.key_store = _FakeKeyStore()
    app.state.byok._factory = object()  # the fake table stands in for Postgres
    service = _AgentService()
    app.state.query_service = service
    client = TestClient(app, raise_server_exceptions=False)
    client.headers["Authorization"] = f"Bearer {USER_KEY}"
    return client, app, service, ours, theirs


def _save(client, **overrides):
    body = {"provider": "deepinfra", "model": "deepseek-ai/DeepSeek-V4-Flash",
            "api_key": PROVIDER_KEY, **overrides}
    return client.put("/auth/llm-key", json=body)


def test_the_api_never_returns_the_key(api):
    client, *_ = api
    saved = _save(client)
    assert saved.status_code == 200, saved.text
    assert saved.json()["test"]["ok"] is True

    state = client.get("/auth/llm-key").json()
    assert state["available"] is True
    assert state["key"]["key_hint"] == "WXYZ"
    assert PROVIDER_KEY not in saved.text + client.get("/auth/llm-key").text
    assert any(p["id"] == "anthropic" for p in state["providers"])


def test_questions_run_on_the_users_key_and_bill_them_not_us(api):
    client, app, service, ours, theirs = api
    assert _save(client).status_code == 200

    r = client.post("/query", json={"question": "what is covered?", "stream": False})

    assert r.status_code == 200, r.text
    assert BYOK_TAG in service.models[-1].tags
    # Our side: only the rerank. Theirs: the agent's turns.
    assert ours[-1]["input_tokens"] == 100 and ours[-1]["tokens"] == 2
    assert theirs[-1]["input_tokens"] == 2000 and theirs[-1]["tokens"] == 300
    assert theirs[-1]["meta"]["model"] == "deepseek-ai/DeepSeek-V4-Flash"


def test_switched_off_means_the_servers_model_and_our_bill(api):
    client, app, service, ours, theirs = api
    assert _save(client).status_code == 200
    assert client.patch("/auth/llm-key", json={"enabled": False}).status_code == 200

    r = client.post("/query", json={"question": "what is covered?", "stream": False})

    assert r.status_code == 200, r.text
    assert service.models[-1] is None
    assert ours[-1]["input_tokens"] == 2100 and theirs == []


def test_a_failing_provider_is_reported_not_retried_on_ours(api):
    client, app, service, ours, theirs = api
    assert _save(client).status_code == 200
    service.fail_with = _status_error(openai.AuthenticationError, 401)

    r = client.post("/query", json={"question": "what is covered?", "stream": False})

    assert r.status_code == 502
    detail = r.json()["detail"]
    assert detail["code"] == "byok_provider_error"
    assert "rejected the API key" in detail["message"]
    assert len(service.models) == 1  # one attempt, on their key only
    state = client.get("/auth/llm-key").json()
    assert "rejected the API key" in state["key"]["last_error"]


def test_an_exhausted_quota_does_not_block_a_user_on_their_own_key(api, monkeypatch):
    from graphrag.limits.service import LimitBreach

    client, app, *_ = api
    breach = LimitBreach(limit="tokens_per_day", used=10, maximum=10, retry_after=60)
    monkeypatch.setattr(app.state.limits, "check_tokens", lambda user_id, limits: breach)

    blocked = client.post("/query", json={"question": "what is covered?", "stream": False})
    assert blocked.status_code == 429

    assert _save(client).status_code == 200
    allowed = client.post("/query", json={"question": "what is covered?", "stream": False})
    assert allowed.status_code == 200, allowed.text


def test_tests_are_rate_limited_per_user(api):
    client, app, *_ = api
    app.state.container.settings.byok.test_rate_limit = "2/hour"
    assert _save(client).status_code == 200
    assert client.post("/auth/llm-key/test").status_code == 200
    limited = client.post("/auth/llm-key/test")
    assert limited.status_code == 429
    assert limited.json()["detail"]["code"] == "rate_limited"
