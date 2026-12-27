"""OAuth 2.1 for connected AI apps — the authorization-server side.

The MCP SDK supplies the protocol handlers (`/authorize`, `/token`, `/register`,
`/revoke`: request parsing, PKCE, redirect matching, error shapes). This module
supplies what they delegate: who the clients are, what the account holder
approved, and the tokens. The rules worth knowing:

- **Nothing is granted at registration.** Any app may register (that is how
  claude.ai and ChatGPT connect); none reaches an account until its owner
  approves it on the consent page, which names the app and where it will send
  the result.
- **PKCE always** (the SDK enforces S256), and codes are single-use: a code
  presented twice revokes everything issued from it (RFC 6749 §4.1.2).
- **Refresh tokens rotate.** A rotated one presented again long after rotation
  means it was copied, and the grant is revoked. A second presentation within
  seconds is treated as the client racing itself and simply refused.
- **Tokens are bound to this server's MCP address** (RFC 8707); a token minted
  for any other resource is refused.
- **Every credential is stored hashed**, client secrets included — which is why
  client authentication is reimplemented here rather than the SDK's, which
  compares stored plaintext.
"""

from __future__ import annotations

import base64
import hmac
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote, urlparse

from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from graphrag.config.settings import McpCfg
from graphrag.core.logging import get_logger
from graphrag.mcp.store import ClientRow, OAuthStore, digest
from graphrag.mcp.urls import McpUrls

log = get_logger(__name__)

SCOPE_READ = "rag"
SCOPE_WRITE = "rag.write"
OFFLINE = "offline_access"
SCOPES = [SCOPE_READ, SCOPE_WRITE]

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_FORBIDDEN_SCHEMES = {"javascript", "data", "file", "vbscript", "about", "blob", "chrome"}
# A refresh token reused within this window is a client racing itself, not theft.
_ROTATION_GRACE_S = 30.0


class ConsentError(Exception):
    """The consent request is gone: expired, already answered, or never existed."""


@dataclass(frozen=True)
class UserInfo:
    user_id: str
    tenant_id: str
    role: str
    email: str
    active: bool = True


class GrantCode(AuthorizationCode):
    grant_id: str


class GrantRefreshToken(RefreshToken):
    grant_id: str


class RegisteredClient(OAuthClientInformationFull):
    """A registered app, with loopback redirects matched as RFC 8252 §7.3 asks:
    a native app (Claude Code, Cursor) picks a free port at run time, so for
    `http://localhost`/`127.0.0.1`/`[::1]` the port is not part of the match."""

    def validate_redirect_uri(self, redirect_uri):
        if redirect_uri is not None and self.redirect_uris:
            asked = urlparse(str(redirect_uri))
            if asked.scheme == "http" and asked.hostname in _LOOPBACK:
                for registered in self.redirect_uris:
                    known = urlparse(str(registered))
                    if (
                        known.scheme == "http"
                        and known.hostname == asked.hostname
                        and (known.path or "/") == (asked.path or "/")
                    ):
                        return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def check_redirect_uris(uris) -> None:
    """Refuse redirect targets that could run code or leave TLS.

    Custom schemes stay allowed, though the MCP spec's wording is "localhost or
    HTTPS": native apps register them (`cursor://…`), OAuth for native apps
    (RFC 8252 §7.1) sanctions them, PKCE keeps an intercepted code useless, and
    the consent page names the scheme rather than a host. Refusing them would
    lock those apps out of signing in, not make anyone safer."""
    if not uris:
        raise RegistrationError("invalid_redirect_uri", "At least one redirect URI is required.")
    for uri in uris:
        parsed = urlparse(str(uri))
        scheme = parsed.scheme.lower()
        if not scheme or scheme in _FORBIDDEN_SCHEMES:
            raise RegistrationError(
                "invalid_redirect_uri", f"Redirect scheme not allowed: {scheme!r}"
            )
        if parsed.fragment:
            raise RegistrationError(
                "invalid_redirect_uri", "Redirect URIs cannot carry a fragment."
            )
        if scheme == "http" and parsed.hostname not in _LOOPBACK:
            raise RegistrationError(
                "invalid_redirect_uri", "Plain http is only allowed for loopback addresses."
            )


def describe_redirect(uri: str) -> tuple[str, str]:
    """Where the consent page says the result goes, and what kind of place it is.

    The MCP spec asks the authorization page to show the redirect host plainly,
    and to warn harder when it is localhost: a program on this computer, which
    the user should only approve if they just started connecting from one.
    """
    parsed = urlparse(uri)
    scheme = parsed.scheme.lower()
    if scheme == "http" and parsed.hostname in _LOOPBACK:
        port = f":{parsed.port}" if parsed.port else ""
        return "local", f"{parsed.hostname}{port}"
    if scheme == "https":
        return "web", parsed.hostname or ""
    # A native app's own scheme (cursor://…): name the scheme, which is what
    # decides which program receives it.
    return "app", f"{scheme}://{parsed.netloc}" if parsed.netloc else f"{scheme}:"


def _basic(header: str) -> tuple[str, str]:
    try:
        decoded = base64.b64decode(header.removeprefix("Basic ")).decode("utf-8")
        client_id, secret = decoded.split(":", 1)
    except (ValueError, UnicodeDecodeError):
        raise AuthenticationError("Invalid Basic authentication header") from None
    return unquote(client_id), unquote(secret)


class HashedSecretAuthenticator(ClientAuthenticator):
    """RFC 6749 §2.3 client authentication against a stored hash."""

    def __init__(self, provider: GraphragOAuthProvider) -> None:
        super().__init__(provider)
        self._oauth = provider

    async def authenticate_request(self, request) -> OAuthClientInformationFull:
        form = await request.form()
        header = request.headers.get("Authorization", "")
        client_id = form.get("client_id")
        basic_secret = None
        if header.startswith("Basic "):
            basic_id, basic_secret = _basic(header)
            if client_id and basic_id != client_id:
                raise AuthenticationError("Client ID mismatch in Basic auth")
            client_id = client_id or basic_id
        if not client_id:
            raise AuthenticationError("Missing client_id")

        row = await self._oauth.store.get_client(str(client_id))
        if row is None:
            raise AuthenticationError("Invalid client_id")
        client = self._oauth.client_from(row)
        method = client.token_endpoint_auth_method or "client_secret_post"
        if method == "none":
            return client
        if method == "client_secret_basic":
            if not header.startswith("Basic "):
                raise AuthenticationError("Missing Basic authentication")
            offered = basic_secret
        else:
            raw = form.get("client_secret")
            offered = raw if isinstance(raw, str) else None
        if not row.secret_hash or not offered:
            raise AuthenticationError("Client secret is required")
        if not hmac.compare_digest(digest(offered), row.secret_hash):
            raise AuthenticationError("Invalid client_secret")
        return client


class GraphragOAuthProvider:
    """`OAuthAuthorizationServerProvider` over an `OAuthStore`."""

    def __init__(self, store: OAuthStore, urls: McpUrls, cfg: McpCfg | None = None) -> None:
        self.store = store
        self.urls = urls
        self.cfg = cfg or McpCfg()
        self._last_purge = 0.0

    async def tidy(self) -> None:
        """Expired rows out, at most hourly, riding on traffic that writes
        anyway rather than on a scheduler of its own."""
        now = time.monotonic()
        if now - self._last_purge < 3600:
            return
        self._last_purge = now
        try:
            await self.store.purge_expired(datetime.now(UTC) - timedelta(days=1))
        except Exception as exc:  # housekeeping must never fail a sign-in
            log.warning("oauth_purge_failed", error=str(exc))

    # -- clients ----------------------------------------------------------------

    def client_from(self, row: ClientRow) -> RegisteredClient:
        data: dict[str, Any] = {**row.info, "client_id": row.client_id, "client_secret": None}
        return RegisteredClient.model_validate(data)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = await self.store.get_client(client_id)
        return self.client_from(row) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not self.cfg.allow_registration:
            raise RegistrationError(
                "invalid_client_metadata", "This server does not accept new app registrations."
            )
        check_redirect_uris(client_info.redirect_uris)
        name = " ".join((client_info.client_name or "").split())[:200] or "Unnamed app"
        info = client_info.model_dump(
            mode="json", exclude_none=True,
            exclude={
                "client_id", "client_secret", "client_id_issued_at", "client_secret_expires_at",
            },
        )
        secret = client_info.client_secret
        await self.store.add_client(
            ClientRow(client_info.client_id, digest(secret) if secret else None, name, info)
        )
        log.info("oauth_client_registered", client_id=client_info.client_id, name=name)

    # -- authorization: the consent page -------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource and params.resource.rstrip("/") != self.urls.resource.rstrip("/"):
            raise AuthorizeError(
                "invalid_request", "This server issues tokens for its own MCP endpoint only."
            )
        token = secrets.token_urlsafe(32)
        payload = {
            "state": params.state,
            "scopes": list(params.scopes or []),
            "code_challenge": params.code_challenge,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "resource": params.resource,
        }
        expires = datetime.now(UTC) + timedelta(seconds=self.cfg.request_ttl_s)
        await self.store.add_request(digest(token), client.client_id, payload, expires)
        return f"{self.urls.consent}?request={token}"

    async def describe(self, token: str) -> dict:
        """What the consent page shows: who is asking, for what, and where the
        answer goes. The redirect host is shown because it is the one thing a
        lookalike app name cannot fake."""
        hit = await self.store.peek_request(digest(token))
        if hit is None:
            raise ConsentError("This request has expired. Start connecting again from the app.")
        client_id, params = hit
        row = await self.store.get_client(client_id)
        requested = params.get("scopes") or []
        kind, shown = describe_redirect(params.get("redirect_uri") or "")
        return {
            "client_name": row.name if row else "Unknown app",
            "redirect_host": shown,
            "redirect_kind": kind,
            "wants_write": SCOPE_WRITE in requested or not requested,
        }

    async def approve(self, token: str, user_id: str, allow_write: bool) -> str:
        hit = await self.store.take_request(digest(token))
        if hit is None:
            raise ConsentError("This request has expired. Start connecting again from the app.")
        client_id, params = hit
        requested = params.get("scopes") or []
        scopes = [SCOPE_READ]
        if allow_write and (SCOPE_WRITE in requested or not requested):
            scopes.append(SCOPE_WRITE)
        if OFFLINE in requested:
            scopes.append(OFFLINE)
        grant_id = await self.store.grant(user_id, client_id, scopes)
        code = "grc_" + secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + timedelta(seconds=self.cfg.code_ttl_s)
        await self.store.add_code(
            digest(code), grant_id, client_id, user_id, {**params, "scopes": scopes}, expires
        )
        log.info("oauth_approved", client_id=client_id, user_id=user_id, scopes=scopes)
        await self.tidy()
        return construct_redirect_uri(
            params["redirect_uri"], code=code, state=params.get("state"), iss=self.urls.issuer
        )

    async def deny(self, token: str) -> str:
        hit = await self.store.take_request(digest(token))
        if hit is None:
            raise ConsentError("This request has expired.")
        _, params = hit
        return construct_redirect_uri(
            params["redirect_uri"], error="access_denied",
            error_description="The account holder declined.",
            state=params.get("state"), iss=self.urls.issuer,
        )

    # -- codes and tokens ---------------------------------------------------------------

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> GrantCode | None:
        row = await self.store.get_code(digest(authorization_code))
        if row is None or row.client_id != client.client_id:
            return None
        if row.used:
            await self.store.revoke_grant(row.grant_id)
            log.warning("oauth_code_replayed", client_id=row.client_id)
            return None
        p = row.params
        return GrantCode(
            code=authorization_code, scopes=p.get("scopes") or [SCOPE_READ],
            expires_at=row.expires_at, client_id=row.client_id,
            code_challenge=p["code_challenge"], redirect_uri=p["redirect_uri"],
            redirect_uri_provided_explicitly=p["redirect_uri_provided_explicitly"],
            resource=p.get("resource"), subject=row.user_id, grant_id=row.grant_id,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: GrantCode
    ) -> OAuthToken:
        if not await self.store.use_code(digest(authorization_code.code)):
            await self.store.revoke_grant(authorization_code.grant_id)
            raise TokenError("invalid_grant", "authorization code was already used")
        return await self._issue(
            client.client_id, authorization_code.grant_id, authorization_code.subject or "",
            authorization_code.scopes,
        )

    async def _issue(
        self, client_id: str, grant_id: str, user_id: str, scopes: list[str]
    ) -> OAuthToken:
        access = "gro_" + secrets.token_urlsafe(32)
        refresh = "grr_" + secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        resource = self.urls.resource
        await self.store.add_token(
            digest(access), "access", grant_id, client_id, user_id, scopes, resource,
            now + timedelta(seconds=self.cfg.access_token_ttl_s),
        )
        await self.store.add_token(
            digest(refresh), "refresh", grant_id, client_id, user_id, scopes, resource,
            now + timedelta(seconds=self.cfg.refresh_token_ttl_s),
        )
        return OAuthToken(
            access_token=access, token_type="Bearer", expires_in=self.cfg.access_token_ttl_s,
            scope=" ".join(scopes), refresh_token=refresh,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> GrantRefreshToken | None:
        row = await self.store.get_token(digest(refresh_token))
        if row is None or row.kind != "refresh" or row.client_id != client.client_id:
            return None
        if row.revoked_at is not None:
            # A token retired long ago is back: someone kept a copy. One retired
            # seconds ago is the client racing itself, and is only refused.
            stale = time.time() - row.revoked_at > _ROTATION_GRACE_S
            if stale and await self.store.revoke_grant(row.grant_id):
                log.warning("oauth_refresh_reused", client_id=row.client_id)
            return None
        return GrantRefreshToken(
            token=refresh_token, client_id=row.client_id, scopes=row.scopes,
            expires_at=int(row.expires_at), resource=row.resource, subject=row.user_id,
            grant_id=row.grant_id,
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: GrantRefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        if not await self.store.revoke_token(digest(refresh_token.token)):
            # Lost a race with another refresh of the same token.
            raise TokenError("invalid_grant", "refresh token was already used")
        await self.tidy()
        return await self._issue(
            client.client_id, refresh_token.grant_id, refresh_token.subject or "",
            scopes or refresh_token.scopes,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = await self.store.get_token(digest(token))
        if row is None or row.kind != "access" or row.revoked or row.expires_at < time.time():
            return None
        return AccessToken(
            token=token, client_id=row.client_id, scopes=row.scopes,
            expires_at=int(row.expires_at), resource=row.resource, subject=row.user_id,
            claims={"grant_id": row.grant_id},
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if isinstance(token, GrantRefreshToken):
            # RFC 7009 §2.1: a revoked refresh token takes its grant's access
            # tokens with it. The client is disconnecting; let it.
            await self.store.revoke_grant(token.grant_id)
        else:
            await self.store.revoke_token(digest(token.token))


class McpTokenVerifier:
    """Who is calling `/mcp`. Three kinds of bearer token:

    - `gro_…` — an OAuth access token from the flow above;
    - `grk_…` — a personal API key, for agents configured by hand (Claude
      Code, Cursor, scripts). Full access, like the key itself;
    - `dev-<name>` — only when the deployment runs with auth off, mirroring
      the `X-User-Id` development identity.
    """

    def __init__(
        self,
        store: OAuthStore,
        urls: McpUrls | None,
        *,
        load_user: Callable[[str], Awaitable[UserInfo | None]],
        resolve_key: Callable[[str], Awaitable[UserInfo | None]],
        dev_identity: Callable[[str], str] | None = None,
    ) -> None:
        self.store = store
        self._urls = urls
        self._load_user = load_user
        self._resolve_key = resolve_key
        self._dev = dev_identity
        self._touched: dict[str, float] = {}

    async def verify_token(self, token: str) -> AccessToken | None:
        if token.startswith("gro_"):
            return await self._oauth(token)
        if token.startswith("grk_"):
            user = await self._resolve_key(token)
            if user is None or not user.active:
                return None
            return self._access(token, "api-key", [SCOPE_READ, SCOPE_WRITE], None, user, "api_key")
        if self._dev is not None and token.startswith("dev-"):
            tenant = self._dev(token[4:])
            user = UserInfo(tenant, tenant, "dev", "")
            return self._access(token, "dev", [SCOPE_READ, SCOPE_WRITE], None, user, "dev")
        return None

    async def _oauth(self, token: str) -> AccessToken | None:
        row = await self.store.get_token(digest(token))
        if row is None or row.kind != "access" or row.revoked or row.expires_at < time.time():
            return None
        if self._urls is not None and row.resource and (
            row.resource.rstrip("/") != self._urls.resource.rstrip("/")
        ):
            return None
        user = await self._load_user(row.user_id)
        if user is None or not user.active:
            return None
        # "Last used" for the account page, written at most once a minute per
        # connection rather than on every tool call.
        now = time.monotonic()
        if now - self._touched.get(row.grant_id, 0.0) > 60:
            self._touched[row.grant_id] = now
            try:
                await self.store.touch_grant(row.grant_id)
            except Exception as exc:  # bookkeeping must not refuse a valid token
                log.warning("oauth_touch_failed", error=str(exc))
        access = self._access(token, row.client_id, row.scopes, int(row.expires_at), user, "oauth")
        access.claims["grant_id"] = row.grant_id
        return access

    @staticmethod
    def _access(token, client_id, scopes, expires_at, user: UserInfo, via: str) -> AccessToken:
        return AccessToken(
            token=token, client_id=client_id, scopes=list(scopes), expires_at=expires_at,
            subject=user.user_id,
            claims={
                "tenant_id": user.tenant_id, "role": user.role, "email": user.email, "via": via,
            },
        )


__all__ = [
    "OFFLINE",
    "SCOPES",
    "SCOPE_READ",
    "SCOPE_WRITE",
    "ConsentError",
    "GraphragOAuthProvider",
    "HashedSecretAuthenticator",
    "McpTokenVerifier",
    "RegisteredClient",
    "UserInfo",
    "check_redirect_uris",
    "describe_redirect",
]
