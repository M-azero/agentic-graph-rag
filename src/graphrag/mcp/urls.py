"""Every public URL the MCP and OAuth flows hand out, derived in one place.

Connectors are strict about these, and they fail silently when one is off: the
protected-resource document's `resource` must be exactly the MCP address the
user typed, and an authorization server's metadata must sit where RFC 8414 says
a client will look for it. So they are computed from a single configured value,
`GRAPHRAG_PUBLIC_API_URL`, never from a request's Host header — a header the
caller chooses must not decide where another app is told to sign in.

Behind the bundled proxy the API is served under `/api` (stripped before it
reaches us), while the two `/.well-known/oauth-*` documents are proxied at the
origin root unchanged. The paths this API actually serves are therefore:

    /mcp                                          the MCP endpoint
    /.well-known/oauth-protected-resource[/…]     RFC 9728 metadata
    /.well-known/oauth-authorization-server       RFC 8414 metadata
    /oauth/authorize, /oauth/token, /oauth/register, /oauth/revoke

The issuer is the bare origin. An issuer with a path pushes its metadata to a
path-inserted location some clients do not try; the origin works everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

MCP_PATH = "/mcp"
PRM_PATH = "/.well-known/oauth-protected-resource"
AS_METADATA_PATH = "/.well-known/oauth-authorization-server"


@dataclass(frozen=True)
class McpUrls:
    api: str  # the public API base, no trailing slash
    app: str  # the public web app base, no trailing slash

    @property
    def origin(self) -> str:
        parsed = urlparse(self.api)
        return f"{parsed.scheme}://{parsed.netloc}"

    @property
    def resource(self) -> str:
        """The MCP address users paste into their AI app."""
        return self.api + MCP_PATH

    @property
    def issuer(self) -> str:
        return self.origin

    @property
    def resource_metadata(self) -> str:
        """RFC 9728 §3.1: the well-known name inserted before the resource path."""
        return self.origin + PRM_PATH + urlparse(self.resource).path

    @property
    def prm_route(self) -> str:
        """The path this API serves the resource metadata on (see module doc)."""
        return PRM_PATH + urlparse(self.resource).path

    def endpoint(self, name: str) -> str:
        return f"{self.api}/oauth/{name}"

    @property
    def consent(self) -> str:
        return self.app + "/connect"


def urls_from(public_api_url: str | None, public_app_url: str | None = None) -> McpUrls | None:
    """None when no public URL is configured: OAuth is then unavailable."""
    api = (public_api_url or "").strip().rstrip("/")
    if not api:
        return None
    parsed = urlparse(api)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("GRAPHRAG_PUBLIC_API_URL must be an absolute http(s) URL")
    app = (public_app_url or "").strip().rstrip("/") or f"{parsed.scheme}://{parsed.netloc}"
    shown = urlparse(app)
    if shown.scheme not in ("http", "https") or not shown.netloc:
        # The consent page is where a browser is redirected mid-sign-in.
        raise ValueError("GRAPHRAG_PUBLIC_APP_URL must be an absolute http(s) URL")
    return McpUrls(api=api, app=app)


__all__ = ["AS_METADATA_PATH", "MCP_PATH", "PRM_PATH", "McpUrls", "urls_from"]
