"""HTTP clients that will only connect to the public internet.

`core.net.assert_public_url` checks a URL when it is saved. That is not enough
for a URL the server will call again and again on a user's behalf — a model
provider's base URL, an outside MCP server — because the check and the
connection resolve the name separately. A hostname that answers with a public
address at save time and `169.254.169.254` a minute later (DNS rebinding) walks
straight past a save-time check, and so does a public endpoint that answers with
a redirect to an internal one.

These clients close both holes at the one point no caller can route around: the
socket. Every connection resolves the name itself, refuses if *any* answer is
private, loopback, link-local or reserved, and then connects to the address it
just vetted — so the address checked is the address used. TLS still verifies
the certificate against the hostname, because httpcore takes the SNI name from
the URL, not from the socket. Redirects are not followed at all, and proxy
settings from the environment are ignored (a proxy would make the far end, not
us, choose the address).

`allow_private=True` exists for development, where the provider is often a model
server on localhost; production configuration leaves it off.
"""

from __future__ import annotations

import asyncio
import functools
import ipaddress
import socket
from collections.abc import Iterable

import httpcore
import httpx

from graphrag.core.logging import get_logger
from graphrag.core.net import is_public_ip

log = get_logger(__name__)

DEFAULT_LIMITS = httpx.Limits(max_connections=50, max_keepalive_connections=20)


class BlockedAddressError(httpcore.ConnectError):
    """The destination resolves somewhere this server must not connect to.

    A `ConnectError` subclass so every layer above (httpx, the OpenAI SDK, the
    MCP client) treats it as the connection failure it is, while the message
    still says why.
    """


def _vetted(host: str, addresses: Iterable[str], allow_private: bool) -> list[str]:
    ordered = list(dict.fromkeys(addresses))
    if not ordered:
        raise BlockedAddressError(f"could not resolve {host}")
    if allow_private:
        return ordered
    for address in ordered:
        try:
            public = is_public_ip(ipaddress.ip_address(address))
        except ValueError:
            public = False
        if not public:
            # The host, never the address: naming which internal range answered
            # would turn a refused call into a network scanner.
            log.warning("outbound_blocked", host=host)
            raise BlockedAddressError(
                f"{host} resolves to a private or reserved address; "
                "only public endpoints can be used"
            )
    return ordered


class _PublicOnlyAsyncBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, allow_private: bool) -> None:
        self._inner = httpcore.AnyIOBackend()
        self._allow_private = allow_private

    async def connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise BlockedAddressError(f"could not resolve {host}") from None
        addresses = _vetted(host, (info[4][0] for info in infos), self._allow_private)
        failure: Exception | None = None
        for address in addresses:
            try:
                return await self._inner.connect_tcp(
                    address, port, timeout=timeout,
                    local_address=local_address, socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or BlockedAddressError(f"could not connect to {host}")

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise BlockedAddressError("unix sockets are not reachable from here")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PublicOnlySyncBackend(httpcore.NetworkBackend):
    def __init__(self, allow_private: bool) -> None:
        self._inner = httpcore.SyncBackend()
        self._allow_private = allow_private

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise BlockedAddressError(f"could not resolve {host}") from None
        addresses = _vetted(host, (info[4][0] for info in infos), self._allow_private)
        failure: Exception | None = None
        for address in addresses:
            try:
                return self._inner.connect_tcp(
                    address, port, timeout=timeout,
                    local_address=local_address, socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or BlockedAddressError(f"could not connect to {host}")

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise BlockedAddressError("unix sockets are not reachable from here")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


class PublicOnlyAsyncTransport(httpx.AsyncHTTPTransport):
    """`AsyncHTTPTransport` on the vetting backend.

    `super().__init__` is skipped on purpose: it would build a pool on the
    default network backend, which is the one thing being replaced. `_pool` is
    the only state the parent's methods read.
    """

    def __init__(self, *, allow_private: bool = False, limits: httpx.Limits = DEFAULT_LIMITS):
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=_PublicOnlyAsyncBackend(allow_private),
        )


class PublicOnlyTransport(httpx.HTTPTransport):
    def __init__(self, *, allow_private: bool = False, limits: httpx.Limits = DEFAULT_LIMITS):
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=_PublicOnlySyncBackend(allow_private),
        )


def public_async_client(
    *, allow_private: bool = False, timeout: float = 60.0, **kwargs
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=PublicOnlyAsyncTransport(allow_private=allow_private),
        timeout=timeout, follow_redirects=False, trust_env=False, **kwargs,
    )


def public_client(*, allow_private: bool = False, timeout: float = 60.0, **kwargs) -> httpx.Client:
    return httpx.Client(
        transport=PublicOnlyTransport(allow_private=allow_private),
        timeout=timeout, follow_redirects=False, trust_env=False, **kwargs,
    )


# -- the same guard on httpx2 -------------------------------------------------------
#
# The MCP SDK talks HTTP through httpx2, a separate package with the same shape
# as httpx (httpcore2 underneath, the same network-backend seam). An outside
# MCP server is exactly the kind of address this module exists for — called
# again and again, chosen by configuration — so its client gets the same
# connect-time vetting. Built on first use: nothing else in the app imports
# httpx2.


@functools.cache
def _httpx2_transport_class():
    import httpcore2
    import httpx2

    class BlockedAddressError2(httpcore2.ConnectError):
        """`BlockedAddressError` for httpcore2, so httpx2 maps it to its own
        `ConnectError` like any other refused connection."""

    class Backend(httpcore2.AsyncNetworkBackend):
        def __init__(self, allow_private: bool) -> None:
            self._inner = httpcore2.AnyIOBackend()
            self._allow_private = allow_private

        async def connect_tcp(
            self, host, port, timeout=None, local_address=None, socket_options=None
        ):
            loop = asyncio.get_running_loop()
            try:
                infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except socket.gaierror:
                raise BlockedAddressError2(f"could not resolve {host}") from None
            try:
                addresses = _vetted(host, (i[4][0] for i in infos), self._allow_private)
            except BlockedAddressError as exc:
                raise BlockedAddressError2(str(exc)) from None
            failure: Exception | None = None
            for address in addresses:
                try:
                    return await self._inner.connect_tcp(
                        address, port, timeout=timeout,
                        local_address=local_address, socket_options=socket_options,
                    )
                except (httpcore2.ConnectError, httpcore2.ConnectTimeout) as exc:
                    failure = exc
            raise failure or BlockedAddressError2(f"could not connect to {host}")

        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise BlockedAddressError2("unix sockets are not reachable from here")

        async def sleep(self, seconds: float) -> None:
            await self._inner.sleep(seconds)

    class Transport(httpx2.AsyncHTTPTransport):
        """As `PublicOnlyAsyncTransport`: the parent's pool is replaced, not built."""

        def __init__(self, *, allow_private: bool = False) -> None:
            self._pool = httpcore2.AsyncConnectionPool(
                ssl_context=httpx2.create_ssl_context(),
                max_connections=20,
                max_keepalive_connections=10,
                keepalive_expiry=30.0,
                network_backend=Backend(allow_private),
            )

    return Transport


def public_httpx2_client(
    *, allow_private: bool = False, timeout: float = 30.0, headers: dict | None = None
):
    """An `httpx2.AsyncClient` that only reaches public addresses — for the
    MCP SDK's `streamable_http_client(http_client=...)`."""
    import httpx2

    return httpx2.AsyncClient(
        transport=_httpx2_transport_class()(allow_private=allow_private),
        timeout=httpx2.Timeout(timeout, connect=min(timeout, 10.0)),
        follow_redirects=False, trust_env=False, headers=headers,
    )


__all__ = [
    "BlockedAddressError",
    "PublicOnlyAsyncTransport",
    "PublicOnlyTransport",
    "public_async_client",
    "public_client",
    "public_httpx2_client",
]
