"""Bring your own model key: a user's questions answered on their own account.

The point is cost and control. A user who already pays a provider can point
this service at that account; their questions stop drawing on the deployment's
budget, they keep the provider's own dashboard and limits, and nothing about
the rest of the pipeline changes. Retrieval, the guard and ingestion stay on
the deployment's keys (see `ByokCfg`).

What makes it safe to hold someone else's key:

- **Encrypted at rest, bound to its owner** (`core.secretbox`). With no
  `GRAPHRAG_SECRETS_KEY` the feature is simply off: there is no plaintext mode.
- **Never sent back.** The API returns a four-character hint and nothing else;
  provider error text is passed through `redact_secrets` before anyone sees it.
- **Changing where the key goes needs the key.** A save that moves an existing
  key to a different provider or base URL must include the key again.
  Otherwise one unattended session would be enough to point a saved key at an
  attacker's server and collect it on the next question.
- **Only public endpoints, checked at the socket** (`core.safehttp`), so a base
  URL cannot be used to reach this server's internal network, by DNS tricks or
  redirects included.
- **No silent fallback.** If the user's provider fails, the question fails with
  the provider's reason. Quietly answering on the deployment's models would
  spend exactly the budget the user asked us not to spend, without telling them.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from graphrag.byok.providers import CUSTOM, preset
from graphrag.config.settings import ByokCfg
from graphrag.core.errors import ProviderError
from graphrag.core.logging import get_logger
from graphrag.core.net import BlockedURLError, assert_public_url
from graphrag.core.redact import redact_secrets
from graphrag.core.safehttp import BlockedAddressError, public_async_client, public_client
from graphrag.core.secretbox import SecretBox, SecretBoxError
from graphrag.db.engine import session_scope
from graphrag.db.models import UserLLMKey
from graphrag.usage.meter import BYOK_TAG

log = get_logger(__name__)

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")
_CACHE_TTL = 30.0
_CACHE_SIZE = 1024
_MODEL_CACHE_SIZE = 256
_MISSING = object()


class ByokError(Exception):
    """A problem with a key the user saved or submitted. `str()` is safe to show."""

    def __init__(self, message: str, *, code: str = "byok_invalid", status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status

    def as_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


class ByokProviderError(ProviderError):
    """The user's own provider failed a question. The message says why, in
    words meant for the person whose account it is."""


@dataclass(frozen=True)
class KeyView:
    """What the API may show about a saved key. Never the key."""

    provider: str
    base_url: str
    model: str
    key_hint: str
    enabled: bool
    last_used_at: datetime | None = None
    last_error: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class ActiveKey:
    """A decrypted key, for the chat path only."""

    user_id: str
    provider: str
    base_url: str
    model: str
    api_key: str = field(repr=False)

    @property
    def label(self) -> str:
        p = preset(self.provider)
        return f"{self.model} · {p.label if p else self.provider} (your key)"

    @property
    def fingerprint(self) -> str:
        raw = "\x00".join((self.user_id, self.base_url, self.model, self.api_key))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class KeyCheck:
    ok: bool
    latency_ms: int
    message: str


@dataclass
class _Row:
    provider: str
    base_url: str
    model: str
    ciphertext: str
    hint: str
    enabled: bool


# -- validation -------------------------------------------------------------------


def _owner(user_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(user_id))
    except (ValueError, AttributeError, TypeError):
        raise ByokError(
            "Your own model key needs a signed-in account.", code="byok_unavailable", status=400
        ) from None


def _aad(owner: uuid.UUID) -> str:
    return f"byok:{owner}"


def clean_model(model: str | None) -> str:
    text = (model or "").strip()
    if not _MODEL_RE.match(text):
        raise ByokError("Enter the model id exactly as your provider names it.")
    return text


def clean_key(api_key: str | None) -> str:
    text = (api_key or "").strip()
    if not (8 <= len(text) <= 512) or any(c.isspace() or not c.isprintable() for c in text):
        raise ByokError("That doesn't look like an API key.")
    if not text.isascii():
        raise ByokError("That doesn't look like an API key.")
    return text


def clean_base_url(url: str | None, *, allow_private: bool) -> str:
    text = (url or "").strip()
    if not text or len(text) > 300:
        raise ByokError("Enter your provider's base URL.")
    parsed = urlparse(text)
    schemes = ("https", "http") if allow_private else ("https",)
    if parsed.scheme not in schemes:
        raise ByokError("The base URL must start with https://.")
    if not parsed.hostname:
        raise ByokError("The base URL has no host.")
    if parsed.username or parsed.password:
        raise ByokError("Put the key in the key field, not in the URL.")
    if parsed.query or parsed.fragment:
        raise ByokError("The base URL can't carry a query string.")
    return text


def describe_failure(exc: BaseException) -> str:
    """A provider failure in words for the account holder, with no secrets in it."""
    import openai

    chain: list[BaseException] = []
    seen: BaseException | None = exc
    while seen is not None and seen not in chain and len(chain) < 8:
        chain.append(seen)
        seen = seen.__cause__ or seen.__context__
    if any(isinstance(e, (BlockedAddressError, BlockedURLError)) for e in chain):
        return "That endpoint resolves to a private address. Only public endpoints can be used."

    status = getattr(exc, "status_code", None)
    if isinstance(exc, openai.AuthenticationError) or status == 401:
        return "Your provider rejected the API key (401). Check it, or paste a new one."
    if status == 402:
        return "Your provider account is out of credit (402)."
    if isinstance(exc, openai.PermissionDeniedError) or status == 403:
        return "This key isn't allowed to use that model (403)."
    if isinstance(exc, openai.NotFoundError) or status == 404:
        return "Your provider doesn't know that model, or the base URL is wrong (404)."
    if isinstance(exc, openai.RateLimitError) or status == 429:
        return "Your provider is rate-limiting this key, or the account is out of credit (429)."
    if isinstance(exc, openai.APITimeoutError):
        return "Your provider didn't answer in time."
    if isinstance(exc, openai.APIConnectionError):
        return "Couldn't reach your provider. Check the base URL."
    detail = redact_secrets(" ".join(str(getattr(exc, "message", "") or exc).split()))[:160]
    if isinstance(exc, openai.BadRequestError) or status == 400:
        return (
            f"Your provider refused the request (400): {detail}. "
            "The model must support tool calling."
        )
    if status:
        return f"Your provider returned an error ({status}): {detail}"
    return f"The call to your provider failed: {detail or type(exc).__name__}"


# -- the service --------------------------------------------------------------------


_PING_TOOL = {
    "type": "function",
    "function": {
        "name": "search_documents",
        "description": "Search the user's documents.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


class ByokService:
    def __init__(self, factory, box: SecretBox | None, cfg: ByokCfg | None = None) -> None:
        self._factory = factory
        self._box = box
        self._cfg = cfg or ByokCfg()
        self._rows: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._models: OrderedDict[str, tuple[str, Any]] = OrderedDict()
        self._async_http = None
        self._sync_http = None

    # -- availability ---------------------------------------------------------

    @property
    def available(self) -> bool:
        return bool(self._cfg.enabled and self._factory is not None and self._box is not None)

    @property
    def unavailable_reason(self) -> str:
        if not self._cfg.enabled:
            return "Bringing your own key is turned off on this server."
        if self._factory is None:
            return "This server has no database, so it can't store a key."
        if self._box is None:
            return "This server has no encryption key configured (GRAPHRAG_SECRETS_KEY)."
        return ""

    def _require(self) -> None:
        if not self.available:
            raise ByokError(self.unavailable_reason, code="byok_unavailable", status=503)

    # -- reading ----------------------------------------------------------------

    async def _row(self, user_id: str) -> _Row | None:
        hit = self._rows.get(user_id)
        if hit is not None and hit[0] > time.monotonic():
            self._rows.move_to_end(user_id)
            return None if hit[1] is _MISSING else hit[1]
        owner = _owner(user_id)
        async with session_scope(self._factory) as s:
            rec = await s.get(UserLLMKey, owner)
            row = None if rec is None else _Row(
                rec.provider, rec.base_url, rec.model, rec.key_ciphertext,
                rec.key_hint, rec.enabled,
            )
        self._rows[user_id] = (time.monotonic() + _CACHE_TTL, _MISSING if row is None else row)
        while len(self._rows) > _CACHE_SIZE:
            self._rows.popitem(last=False)
        return row

    def forget(self, user_id: str | None = None) -> None:
        if user_id is None:
            self._rows.clear()
        else:
            self._rows.pop(user_id, None)

    async def view(self, user_id: str) -> KeyView | None:
        if not self.available:
            return None
        owner = _owner(user_id)
        async with session_scope(self._factory) as s:
            rec = await s.get(UserLLMKey, owner)
            if rec is None:
                return None
            return KeyView(
                provider=rec.provider, base_url=rec.base_url, model=rec.model,
                key_hint=rec.key_hint, enabled=rec.enabled,
                last_used_at=rec.last_used_at, last_error=rec.last_error,
                updated_at=rec.updated_at,
            )

    async def is_active(self, user_id: str) -> bool:
        """Whether this user's questions run on their own key. Never raises:
        it is asked on every message, and a lookup fault must not block chat."""
        if not self.available:
            return False
        try:
            row = await self._row(user_id)
        except ByokError:
            return False
        except Exception as exc:
            log.warning("byok_lookup_failed", error=str(exc))
            return False
        return row is not None and row.enabled

    async def active(self, user_id: str) -> ActiveKey | None:
        """The decrypted key for a question, or None to use the deployment's model."""
        if not self.available:
            return None
        try:
            owner = _owner(user_id)
        except ByokError:
            return None
        row = await self._row(user_id)
        if row is None or not row.enabled:
            return None
        try:
            api_key = self._box.open(row.ciphertext, owner=_aad(owner))
        except SecretBoxError:
            log.warning("byok_key_unreadable", user_id=user_id)
            raise ByokProviderError(
                "Your saved model key can't be read on this server any more. "
                "Paste it again in Account → Your model key, or turn it off."
            ) from None
        return ActiveKey(str(user_id), row.provider, row.base_url, row.model, api_key)

    # -- writing ------------------------------------------------------------------

    async def _check_url(self, url: str) -> None:
        if self._cfg.allow_private_urls:
            return
        try:
            await asyncio.to_thread(assert_public_url, url)
        except BlockedURLError as exc:
            raise ByokError(str(exc)) from None

    def resolve(
        self, provider: str, base_url: str | None, model: str | None
    ) -> tuple[str, str, str]:
        chosen = preset(provider or "")
        if chosen is None:
            raise ByokError("Choose a provider.")
        url = base_url if chosen.id == CUSTOM else chosen.base_url
        return (
            chosen.id,
            clean_base_url(url, allow_private=self._cfg.allow_private_urls),
            clean_model(model),
        )

    async def candidate(
        self, user_id: str, *, provider: str, base_url: str | None, model: str | None,
        api_key: str | None,
    ) -> ActiveKey:
        """The key a save or test would use: the submitted one, or the saved
        one when the destination has not changed."""
        self._require()
        owner = _owner(user_id)
        provider, url, model = self.resolve(provider, base_url, model)
        await self._check_url(url)
        if api_key:
            return ActiveKey(str(user_id), provider, url, model, clean_key(api_key))
        row = await self._row(user_id)
        if row is None:
            raise ByokError("Paste your API key.", code="byok_key_required")
        if (row.provider, row.base_url) != (provider, url):
            raise ByokError(
                "Changing the provider or base URL needs the key again: paste it to confirm.",
                code="byok_key_required",
            )
        try:
            saved = self._box.open(row.ciphertext, owner=_aad(owner))
        except SecretBoxError:
            raise ByokError(
                "Your saved key can't be read on this server any more. Paste it again.",
                code="byok_key_required",
            ) from None
        return ActiveKey(str(user_id), provider, url, model, saved)

    async def save(self, key: ActiveKey, *, enabled: bool = True) -> KeyView:
        self._require()
        owner = _owner(key.user_id)
        sealed = self._box.seal(key.api_key, owner=_aad(owner))
        hint = key.api_key[-4:]
        now = datetime.now(UTC)
        async with session_scope(self._factory) as s:
            rec = await s.get(UserLLMKey, owner)
            if rec is None:
                rec = UserLLMKey(user_id=owner, created_at=now)
                s.add(rec)
            rec.provider, rec.base_url, rec.model = key.provider, key.base_url, key.model
            rec.key_ciphertext, rec.key_hint, rec.enabled = sealed, hint, enabled
            rec.last_error, rec.updated_at = None, now
        self.forget(key.user_id)
        log.info("byok_saved", user_id=key.user_id, provider=key.provider, model=key.model)
        return KeyView(key.provider, key.base_url, key.model, hint, enabled, updated_at=now)

    async def set_enabled(self, user_id: str, enabled: bool) -> KeyView | None:
        self._require()
        owner = _owner(user_id)
        async with session_scope(self._factory) as s:
            rec = await s.get(UserLLMKey, owner)
            if rec is None:
                return None
            rec.enabled = enabled
            rec.updated_at = datetime.now(UTC)
        self.forget(user_id)
        return await self.view(user_id)

    async def delete(self, user_id: str) -> bool:
        self._require()
        owner = _owner(user_id)
        async with session_scope(self._factory) as s:
            rec = await s.get(UserLLMKey, owner)
            if rec is None:
                return False
            await s.delete(rec)
        self.forget(user_id)
        self._drop_models(str(user_id))
        log.info("byok_deleted", user_id=user_id)
        return True

    async def note_outcome(self, user_id: str, error: str | None = None) -> None:
        """Remember when the key was last used and the last thing that went
        wrong, for the account page. Best-effort."""
        if not self.available:
            return
        try:
            owner = _owner(user_id)
            async with session_scope(self._factory) as s:
                rec = await s.get(UserLLMKey, owner)
                if rec is not None:
                    rec.last_used_at = datetime.now(UTC)
                    rec.last_error = (error or None) and error[:300]
        except Exception as exc:
            log.warning("byok_note_failed", error=str(exc))

    async def usage(self, user_id: str) -> dict[str, int]:
        """What this user's own key has spent, today and this month (UTC).

        Read from the durable usage log. Counted by the meter as the answer ran,
        so it is an estimate whenever the provider did not report usage on a
        streamed call; the provider's own dashboard is the invoice.
        """
        empty = {"today_input": 0, "today_output": 0, "month_input": 0,
                 "month_output": 0, "month_questions": 0}
        if self._factory is None:
            return empty
        from sqlalchemy import case, func, select

        from graphrag.db.models import UsageEvent
        from graphrag.usage.recorder import BYOK_TOKENS_IN, BYOK_TOKENS_OUT

        owner = _owner(user_id)
        day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        today_amount = case((UsageEvent.created_at >= day, UsageEvent.amount), else_=0)
        async with session_scope(self._factory) as s:
            rows = (
                await s.execute(
                    select(
                        UsageEvent.kind,
                        func.coalesce(func.sum(UsageEvent.amount), 0),
                        func.coalesce(func.sum(today_amount), 0),
                        func.count(),
                    )
                    .where(
                        UsageEvent.user_id == owner,
                        UsageEvent.kind.in_((BYOK_TOKENS_IN, BYOK_TOKENS_OUT)),
                        UsageEvent.created_at >= month,
                    )
                    .group_by(UsageEvent.kind)
                )
            ).all()
        out = dict(empty)
        for kind, month_sum, today_sum, count in rows:
            side = "input" if kind == BYOK_TOKENS_IN else "output"
            out[f"month_{side}"] = int(month_sum)
            out[f"today_{side}"] = int(today_sum)
            if kind == BYOK_TOKENS_OUT:
                out["month_questions"] = int(count)
        return out

    # -- models ---------------------------------------------------------------------

    def _http(self):
        if self._async_http is None:
            allow = self._cfg.allow_private_urls
            self._async_http = public_async_client(allow_private=allow, timeout=self._cfg.timeout_s)
            self._sync_http = public_client(allow_private=allow, timeout=self._cfg.timeout_s)
        return self._async_http, self._sync_http

    def _build(self, key: ActiveKey, *, max_tokens: int, timeout: float, retries: int):
        from langchain_openai import ChatOpenAI

        async_http, sync_http = self._http()
        return ChatOpenAI(
            model=key.model,
            api_key=key.api_key,
            base_url=key.base_url,
            temperature=self._cfg.temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            max_retries=retries,
            http_async_client=async_http,
            http_client=sync_http,
            # The meter books calls carrying this tag to the user, not to us.
            tags=[BYOK_TAG],
        )

    def chat_model(self, key: ActiveKey):
        """One client per (user, endpoint, model, key), reused across questions.

        Reuse matters beyond the handshake it saves: the agent runner caches
        its compiled graph per model object, so a fresh client per question
        would compile a fresh agent per question.
        """
        cached = self._models.get(key.fingerprint)
        if cached is not None:
            self._models.move_to_end(key.fingerprint)
            return cached[1]
        model = self._build(
            key, max_tokens=self._cfg.max_tokens, timeout=self._cfg.timeout_s, retries=1
        )
        self._models[key.fingerprint] = (key.user_id, model)
        while len(self._models) > _MODEL_CACHE_SIZE:
            self._models.popitem(last=False)
        return model

    def _drop_models(self, user_id: str) -> None:
        for fp in [fp for fp, (owner, _) in self._models.items() if owner == user_id]:
            self._models.pop(fp, None)

    async def test(self, key: ActiveKey) -> KeyCheck:
        """One small real call with a tool attached, because the agent cannot
        work on a model that refuses tools. Raises `ByokError` with the
        provider's reason on failure."""
        model = self._build(key, max_tokens=64, timeout=min(30.0, self._cfg.timeout_s), retries=0)
        started = time.perf_counter()
        try:
            await model.bind_tools([_PING_TOOL]).ainvoke(
                [("human", "This is a connection test. Reply with the single word: ok")]
            )
        except Exception as exc:
            raise ByokError(describe_failure(exc), code="byok_test_failed") from None
        latency = int((time.perf_counter() - started) * 1000)
        return KeyCheck(True, latency, f"Connected to {key.model} in {latency} ms.")

    async def aclose(self) -> None:
        if self._async_http is not None:
            await self._async_http.aclose()
            self._sync_http.close()


__all__ = [
    "ActiveKey",
    "ByokError",
    "ByokProviderError",
    "ByokService",
    "KeyView",
    "KeyCheck",
    "clean_base_url",
    "clean_key",
    "clean_model",
    "describe_failure",
]
