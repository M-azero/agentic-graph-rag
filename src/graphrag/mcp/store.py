"""Where connected-app credentials live: Postgres in service, memory in tests.

The store knows nothing about OAuth rules — expiry, PKCE, rotation policy live
in `oauth.py`. It does guarantee the two operations that must be atomic:

- **a code is used once** (`use_code`): two token requests racing with one
  code cannot both win, and the loser is told it lost, which is how replay is
  detected;
- **a token is revoked once** (`revoke_token`): refresh rotation and reuse
  detection depend on knowing whether *this* call revoked it.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import delete, exists, select, update

from graphrag.db.engine import session_scope
from graphrag.db.models import OAuthClient, OAuthCode, OAuthGrant, OAuthRequest, OAuthToken


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _epoch(value: datetime | None) -> float | None:
    return value.timestamp() if value is not None else None


@dataclass
class ClientRow:
    client_id: str
    secret_hash: str | None
    name: str
    info: dict


@dataclass
class CodeRow:
    grant_id: str
    client_id: str
    user_id: str
    params: dict
    expires_at: float
    used: bool


@dataclass
class TokenRow:
    kind: str
    grant_id: str
    client_id: str
    user_id: str
    scopes: list[str]
    resource: str | None
    expires_at: float
    # When it stopped working: its own revocation or its grant's, whichever
    # came first. Rotation needs the time, not just the fact (see oauth.py).
    revoked_at: float | None = None

    @property
    def revoked(self) -> bool:
        return self.revoked_at is not None


@dataclass
class GrantRow:
    id: str
    client_id: str
    client_name: str
    scopes: list[str]
    created_at: float | None
    last_used_at: float | None = None
    redirect_hosts: list[str] = field(default_factory=list)


class OAuthStore(Protocol):
    async def add_client(self, row: ClientRow) -> None: ...
    async def get_client(self, client_id: str) -> ClientRow | None: ...
    async def add_request(self, id_hash: str, client_id: str, params: dict,
                          expires_at: datetime) -> None: ...
    async def peek_request(self, id_hash: str) -> tuple[str, dict] | None: ...
    async def take_request(self, id_hash: str) -> tuple[str, dict] | None: ...
    async def grant(self, user_id: str, client_id: str, scopes: list[str]) -> str: ...
    async def add_code(self, code_hash: str, grant_id: str, client_id: str, user_id: str,
                       params: dict, expires_at: datetime) -> None: ...
    async def get_code(self, code_hash: str) -> CodeRow | None: ...
    async def use_code(self, code_hash: str) -> bool: ...
    async def add_token(self, token_hash: str, kind: str, grant_id: str, client_id: str,
                        user_id: str, scopes: list[str], resource: str | None,
                        expires_at: datetime) -> None: ...
    async def get_token(self, token_hash: str) -> TokenRow | None: ...
    async def revoke_token(self, token_hash: str) -> bool: ...
    async def revoke_grant(self, grant_id: str, user_id: str | None = None) -> bool: ...
    async def touch_grant(self, grant_id: str) -> None: ...
    async def list_grants(self, user_id: str) -> list[GrantRow]: ...
    async def purge_expired(self, before: datetime) -> None: ...


def _hosts(info: dict) -> list[str]:
    from urllib.parse import urlparse

    hosts = []
    for uri in info.get("redirect_uris") or []:
        parsed = urlparse(str(uri))
        host = parsed.hostname or parsed.scheme
        if host and host not in hosts:
            hosts.append(host)
    return hosts


# A registered app that never got approved is forgotten after this long.
# Registration is open (it has to be, for claude.ai and ChatGPT to connect),
# so without a horizon its table only grows.
_UNUSED_CLIENT_DAYS = 30


class PgOAuthStore:
    # Grants reference users by id, so only a real account can hold one.
    needs_accounts = True

    def __init__(self, factory) -> None:
        self._factory = factory

    async def add_client(self, row: ClientRow) -> None:
        async with session_scope(self._factory) as s:
            s.add(OAuthClient(client_id=row.client_id, secret_hash=row.secret_hash,
                              name=row.name[:200], info=row.info))

    async def get_client(self, client_id: str) -> ClientRow | None:
        async with session_scope(self._factory) as s:
            rec = await s.get(OAuthClient, client_id)
            if rec is None:
                return None
            return ClientRow(rec.client_id, rec.secret_hash, rec.name, dict(rec.info or {}))

    async def add_request(self, id_hash, client_id, params, expires_at) -> None:
        async with session_scope(self._factory) as s:
            s.add(OAuthRequest(id_hash=id_hash, client_id=client_id, params=params,
                               expires_at=expires_at))

    async def peek_request(self, id_hash):
        async with session_scope(self._factory) as s:
            rec = await s.get(OAuthRequest, id_hash)
            if rec is None or rec.expires_at <= _now():
                return None
            return rec.client_id, dict(rec.params or {})

    async def take_request(self, id_hash):
        async with session_scope(self._factory) as s:
            rec = await s.get(OAuthRequest, id_hash, with_for_update=True)
            if rec is None:
                return None
            await s.delete(rec)
            if rec.expires_at <= _now():
                return None
            return rec.client_id, dict(rec.params or {})

    async def grant(self, user_id, client_id, scopes) -> str:
        owner = uuid.UUID(str(user_id))
        async with session_scope(self._factory) as s:
            rec = (
                await s.execute(
                    select(OAuthGrant).where(
                        OAuthGrant.user_id == owner,
                        OAuthGrant.client_id == client_id,
                        OAuthGrant.revoked_at.is_(None),
                    )
                )
            ).scalars().first()
            if rec is None:
                rec = OAuthGrant(user_id=owner, client_id=client_id)
                s.add(rec)
            rec.scopes = " ".join(scopes)
            await s.flush()
            return str(rec.id)

    async def add_code(self, code_hash, grant_id, client_id, user_id, params, expires_at):
        async with session_scope(self._factory) as s:
            s.add(OAuthCode(code_hash=code_hash, grant_id=uuid.UUID(grant_id),
                            client_id=client_id, user_id=uuid.UUID(str(user_id)),
                            params=params, expires_at=expires_at))

    async def get_code(self, code_hash):
        async with session_scope(self._factory) as s:
            rec = await s.get(OAuthCode, code_hash)
            if rec is None:
                return None
            return CodeRow(str(rec.grant_id), rec.client_id, str(rec.user_id),
                           dict(rec.params or {}), rec.expires_at.timestamp(),
                           rec.used_at is not None)

    async def use_code(self, code_hash) -> bool:
        async with session_scope(self._factory) as s:
            done = (
                await s.execute(
                    update(OAuthCode)
                    .where(OAuthCode.code_hash == code_hash, OAuthCode.used_at.is_(None))
                    .values(used_at=_now())
                    .returning(OAuthCode.code_hash)
                )
            ).first()
            return done is not None

    async def add_token(self, token_hash, kind, grant_id, client_id, user_id, scopes,
                        resource, expires_at):
        async with session_scope(self._factory) as s:
            s.add(OAuthToken(token_hash=token_hash, kind=kind, grant_id=uuid.UUID(grant_id),
                             client_id=client_id, user_id=uuid.UUID(str(user_id)),
                             scopes=" ".join(scopes), resource=resource,
                             expires_at=expires_at))

    async def get_token(self, token_hash):
        async with session_scope(self._factory) as s:
            row = (
                await s.execute(
                    select(OAuthToken, OAuthGrant.revoked_at)
                    .join(OAuthGrant, OAuthGrant.id == OAuthToken.grant_id)
                    .where(OAuthToken.token_hash == token_hash)
                )
            ).first()
            if row is None:
                return None
            rec, grant_revoked = row
            stops = [t.timestamp() for t in (rec.revoked_at, grant_revoked) if t is not None]
            return TokenRow(rec.kind, str(rec.grant_id), rec.client_id, str(rec.user_id),
                            rec.scopes.split(), rec.resource, rec.expires_at.timestamp(),
                            min(stops) if stops else None)

    async def revoke_token(self, token_hash) -> bool:
        async with session_scope(self._factory) as s:
            done = (
                await s.execute(
                    update(OAuthToken)
                    .where(OAuthToken.token_hash == token_hash, OAuthToken.revoked_at.is_(None))
                    .values(revoked_at=_now())
                    .returning(OAuthToken.token_hash)
                )
            ).first()
            return done is not None

    async def revoke_grant(self, grant_id, user_id=None) -> bool:
        try:
            gid = uuid.UUID(str(grant_id))
        except ValueError:
            return False
        async with session_scope(self._factory) as s:
            query = update(OAuthGrant).where(OAuthGrant.id == gid, OAuthGrant.revoked_at.is_(None))
            if user_id is not None:
                query = query.where(OAuthGrant.user_id == uuid.UUID(str(user_id)))
            done = (
                await s.execute(query.values(revoked_at=_now()).returning(OAuthGrant.id))
            ).first()
            if done is None:
                return False
            await s.execute(
                update(OAuthToken)
                .where(OAuthToken.grant_id == gid, OAuthToken.revoked_at.is_(None))
                .values(revoked_at=_now())
            )
            return True

    async def touch_grant(self, grant_id) -> None:
        async with session_scope(self._factory) as s:
            await s.execute(
                update(OAuthGrant)
                .where(OAuthGrant.id == uuid.UUID(str(grant_id)))
                .values(last_used_at=_now())
            )

    async def list_grants(self, user_id) -> list[GrantRow]:
        owner = uuid.UUID(str(user_id))
        async with session_scope(self._factory) as s:
            rows = (
                await s.execute(
                    select(OAuthGrant, OAuthClient)
                    .join(OAuthClient, OAuthClient.client_id == OAuthGrant.client_id)
                    .where(OAuthGrant.user_id == owner, OAuthGrant.revoked_at.is_(None))
                    .order_by(OAuthGrant.created_at.desc())
                )
            ).all()
        return [
            GrantRow(str(g.id), c.client_id, c.name, g.scopes.split(),
                     _epoch(g.created_at), _epoch(g.last_used_at), _hosts(c.info or {}))
            for g, c in rows
        ]

    async def purge_expired(self, before: datetime) -> None:
        """Drop what can no longer be used. Rotated refresh tokens are kept
        until their own expiry, which is what reuse detection reads."""
        stale = _now() - timedelta(days=_UNUSED_CLIENT_DAYS)
        async with session_scope(self._factory) as s:
            await s.execute(delete(OAuthRequest).where(OAuthRequest.expires_at < _now()))
            await s.execute(delete(OAuthCode).where(OAuthCode.expires_at < before))
            await s.execute(delete(OAuthToken).where(OAuthToken.expires_at < before))
            await s.execute(
                delete(OAuthClient).where(
                    OAuthClient.created_at < stale,
                    ~exists().where(OAuthGrant.client_id == OAuthClient.client_id),
                )
            )


class MemoryOAuthStore:
    """The same contract over dicts, for tests and database-less development."""

    needs_accounts = False

    def __init__(self) -> None:
        self.clients: dict[str, ClientRow] = {}
        self.requests: dict[str, tuple[str, dict, datetime]] = {}
        self.grants: dict[str, dict] = {}
        self.codes: dict[str, CodeRow] = {}
        self.tokens: dict[str, TokenRow] = {}

    async def add_client(self, row):
        self.clients[row.client_id] = row

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def add_request(self, id_hash, client_id, params, expires_at):
        self.requests[id_hash] = (client_id, params, expires_at)

    async def peek_request(self, id_hash):
        hit = self.requests.get(id_hash)
        if hit is None or hit[2] <= _now():
            return None
        return hit[0], dict(hit[1])

    async def take_request(self, id_hash):
        hit = self.requests.pop(id_hash, None)
        if hit is None or hit[2] <= _now():
            return None
        return hit[0], dict(hit[1])

    async def grant(self, user_id, client_id, scopes):
        for gid, g in self.grants.items():
            if (g["user_id"] == str(user_id) and g["client_id"] == client_id
                    and g["revoked_at"] is None):
                g["scopes"] = list(scopes)
                return gid
        gid = str(uuid.uuid4())
        self.grants[gid] = {"user_id": str(user_id), "client_id": client_id,
                            "scopes": list(scopes), "revoked_at": None,
                            "created_at": _now().timestamp(), "last_used_at": None}
        return gid

    async def add_code(self, code_hash, grant_id, client_id, user_id, params, expires_at):
        self.codes[code_hash] = CodeRow(grant_id, client_id, str(user_id), params,
                                        expires_at.timestamp(), False)

    async def get_code(self, code_hash):
        return self.codes.get(code_hash)

    async def use_code(self, code_hash):
        row = self.codes.get(code_hash)
        if row is None or row.used:
            return False
        row.used = True
        return True

    async def add_token(self, token_hash, kind, grant_id, client_id, user_id, scopes,
                        resource, expires_at):
        self.tokens[token_hash] = TokenRow(kind, grant_id, client_id, str(user_id),
                                           list(scopes), resource, expires_at.timestamp())

    async def get_token(self, token_hash):
        row = self.tokens.get(token_hash)
        if row is None:
            return None
        grant = self.grants.get(row.grant_id, {"revoked_at": 0.0})
        stops = [t for t in (row.revoked_at, grant.get("revoked_at")) if t is not None]
        return TokenRow(row.kind, row.grant_id, row.client_id, row.user_id, list(row.scopes),
                        row.resource, row.expires_at, min(stops) if stops else None)

    async def revoke_token(self, token_hash):
        row = self.tokens.get(token_hash)
        if row is None or row.revoked:
            return False
        row.revoked_at = _now().timestamp()
        return True

    async def revoke_grant(self, grant_id, user_id=None):
        grant = self.grants.get(str(grant_id))
        if grant is None or grant["revoked_at"] is not None:
            return False
        if user_id is not None and grant["user_id"] != str(user_id):
            return False
        stamp = _now().timestamp()
        grant["revoked_at"] = stamp
        for row in self.tokens.values():
            if row.grant_id == str(grant_id) and row.revoked_at is None:
                row.revoked_at = stamp
        return True

    async def touch_grant(self, grant_id):
        if str(grant_id) in self.grants:
            self.grants[str(grant_id)]["last_used_at"] = _now().timestamp()

    async def list_grants(self, user_id):
        out = []
        for gid, g in self.grants.items():
            if g["user_id"] != str(user_id) or g["revoked_at"] is not None:
                continue
            client = self.clients.get(g["client_id"])
            out.append(GrantRow(gid, g["client_id"], client.name if client else "",
                                list(g["scopes"]), g["created_at"], g["last_used_at"],
                                _hosts(client.info if client else {})))
        return out


    async def purge_expired(self, before):
        cutoff = before.timestamp()
        now = _now()
        self.requests = {k: v for k, v in self.requests.items() if v[2] > now}
        self.codes = {k: v for k, v in self.codes.items() if v.expires_at >= cutoff}
        self.tokens = {k: v for k, v in self.tokens.items() if v.expires_at >= cutoff}


__all__ = [
    "ClientRow", "CodeRow", "GrantRow", "MemoryOAuthStore", "OAuthStore", "PgOAuthStore",
    "TokenRow", "digest",
]
