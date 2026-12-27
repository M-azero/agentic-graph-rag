"""Encrypt the few secrets this service has to be able to read back.

Everything else that authenticates someone — passwords, session tokens, API
keys — is stored as a hash, because the server only ever has to *check* it. A
user's own model key is different: the server has to send it to their provider
on every question, so it must be recoverable, and the best that can be done is
to make the database alone useless for recovering it.

AES-256-GCM, with three properties worth naming:

- **The key lives outside the database** (`GRAPHRAG_SECRETS_KEY`). A leaked
  dump or backup holds ciphertext only.
- **Each value is bound to its owner** through GCM's associated data. Copying
  one user's ciphertext into another user's row does not decrypt there, so a
  write-only foothold in the database cannot be turned into "use someone
  else's key".
- **Rotation without a flag day.** The variable may hold several keys separated
  by commas: the first encrypts, every one of them decrypts. Each token names
  the key that sealed it (a short fingerprint), so decryption never has to
  guess, and re-sealing on the next save migrates a value to the newest key.

With no key configured there is no box at all, and callers must refuse to store
anything — storing these in plaintext "for now" is how a temporary shortcut
becomes a breach.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = "v1"
_NONCE_BYTES = 12


class SecretBoxError(ValueError):
    """A key or token that cannot be used. Never carries the secret itself."""


def _decode_key(raw: str) -> bytes:
    text = raw.strip()
    try:
        key = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise SecretBoxError("GRAPHRAG_SECRETS_KEY is not valid base64") from None
    if len(key) != 32:
        raise SecretBoxError(
            "GRAPHRAG_SECRETS_KEY must decode to 32 bytes "
            "(generate one with: python -m graphrag.core.secretbox)"
        )
    return key


def _fingerprint(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


class SecretBox:
    def __init__(self, keys: list[bytes]) -> None:
        if not keys:
            raise SecretBoxError("at least one key is required")
        self._keys = {_fingerprint(k): AESGCM(k) for k in keys}
        self._current = _fingerprint(keys[0])

    @classmethod
    def from_setting(cls, value: str | None) -> SecretBox | None:
        """The box for a `GRAPHRAG_SECRETS_KEY` value, or None when unset."""
        parts = [p for p in (value or "").split(",") if p.strip()]
        if not parts:
            return None
        return cls([_decode_key(p) for p in parts])

    @staticmethod
    def generate_key() -> str:
        return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")

    def seal(self, plaintext: str, *, owner: str) -> str:
        nonce = os.urandom(_NONCE_BYTES)
        sealed = self._keys[self._current].encrypt(
            nonce, plaintext.encode("utf-8"), owner.encode("utf-8")
        )
        body = base64.urlsafe_b64encode(nonce + sealed).decode("ascii")
        return f"{_VERSION}.{self._current}.{body}"

    def open(self, token: str, *, owner: str) -> str:
        try:
            version, kid, body = token.split(".", 2)
        except ValueError:
            raise SecretBoxError("not a sealed value") from None
        if version != _VERSION:
            raise SecretBoxError(f"unknown sealed-value version {version!r}")
        aead = self._keys.get(kid)
        if aead is None:
            raise SecretBoxError(
                "sealed with a key that is no longer configured "
                "(keep the old key in GRAPHRAG_SECRETS_KEY until values are re-saved)"
            )
        try:
            raw = base64.urlsafe_b64decode(body)
            return aead.decrypt(
                raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], owner.encode("utf-8")
            ).decode("utf-8")
        except (InvalidTag, binascii.Error, ValueError):
            # Wrong owner, tampered bytes, or truncation — indistinguishable
            # on purpose, and none of them says anything about the plaintext.
            raise SecretBoxError("sealed value failed authentication") from None

    def needs_reseal(self, token: str) -> bool:
        """Sealed under an older key — worth re-encrypting on the next write."""
        parts = token.split(".", 2)
        return len(parts) == 3 and parts[1] != self._current


if __name__ == "__main__":  # pragma: no cover - operator convenience
    print(SecretBox.generate_key())
