"""Outside tools for the agent: a client for remote MCP servers.

The operator lists servers under `mcp_client.servers`; each shelf's owner
decides whether that shelf may use them. When it may, the servers' tools join
the agent's own as `ext_<server>_<tool>`, and what they return is citable as
`[source: EXT:<server>]`.

Everything that crosses from those servers is untrusted, including what looks
like configuration:

- tool descriptions and schemas are a prompt-injection channel ("tool
  poisoning"): they reach the model on every turn. They are sanitized and
  capped, and only the operator's allowlist is exposed when one is given;
- results are sanitized, capped, and wrapped in the same untrusted-data
  envelope as document text;
- connections go through the public-only HTTP client, so a server whose name
  starts resolving to an internal address is refused at the socket.

A failing server never fails a question. Its tools tell the model they are
unavailable, and the model carries on with the documents.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from langchain_core.tools import StructuredTool

from graphrag.agent.prompts import wrap_untrusted
from graphrag.agent.tools import record_label
from graphrag.config.settings import McpClientCfg, McpServerCfg
from graphrag.core.logging import get_logger
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.trace import step
from graphrag.trace import steps as trace_steps

log = get_logger(__name__)

# `${VAR}` is required; `${VAR:-}` (or `${VAR:-default}`) is optional.
_ENV = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)(?::-([^}]*))?\}")
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9_-]")
_MAX_DESCRIPTION = 400
_MAX_SCHEMA_CHARS = 6000
_MAX_PAGES = 5
_MIN_REFRESH_S = 60
# Argument names LangChain keeps for itself: a tool parameter called `config`
# or `run_manager` is silently replaced by LangChain's own value, and one
# called `self` breaks the call. Such parameters are renamed for the model and
# mapped back before the call goes out.
_RESERVED_ARGS = frozenset({"self", "config", "run_manager"})

Connector = Callable[[McpServerCfg, Mapping[str, str]], AbstractAsyncContextManager[Any]]


class ConfigError(ValueError):
    """A server entry that cannot be used as written."""


@dataclass(frozen=True)
class ExternalTool:
    server: str
    name: str  # the server's own name for it
    qualified: str  # what the model calls it
    description: str
    schema: dict
    # (name the model uses, the server's name) for renamed parameters.
    aliases: tuple[tuple[str, str], ...] = ()


@dataclass
class ServerState:
    cfg: McpServerCfg
    headers: dict[str, str]
    tools: list[ExternalTool] = field(default_factory=list)
    status: str = "pending"
    checked_at: float | None = None


def expand_headers(headers: Mapping[str, str], env: Mapping[str, str]) -> dict[str, str]:
    """`${VAR}` in a header value, filled from the environment.

    A missing or empty `${VAR}` is a configuration error, not an empty
    credential. `${VAR:-}` marks a variable optional, for a key that only
    raises a free service's limits: when it is unset the default after `:-`
    is used, and a header whose optional variable came up empty is not sent
    at all, so `Bearer ${KEY:-}` never goes out as a bare "Bearer".
    """
    out: dict[str, str] = {}
    for key, value in headers.items():
        missing_optional = False

        def lookup(match: re.Match) -> str:
            nonlocal missing_optional
            name, default = match.group(1), match.group(2)
            found = env.get(name, "")
            if found:
                return found
            if default is None:
                raise ConfigError(f"environment variable {name} is not set")
            if not default:
                missing_optional = True
            return default

        filled = _ENV.sub(lookup, value)
        if not missing_optional and filled.strip():
            out[key] = filled
    return out


def check_url(cfg: McpServerCfg) -> None:
    parsed = urlparse(cfg.url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ConfigError("url must be an absolute http(s) URL")
    if parsed.scheme == "http" and not cfg.allow_private:
        raise ConfigError("plain http is only allowed together with allow_private")
    if parsed.username or parsed.password:
        raise ConfigError("put credentials in headers, not in the url")


def _clean(value: Any, limit: int) -> str:
    return " ".join(sanitize_untrusted(str(value or ""), limit).split())


def clean_schema(schema: Any) -> dict | None:
    """The input schema as the model will see it, or None when unusable.

    Descriptions and titles inside it are text from the server like any other,
    so they are sanitized and shortened; a schema too large to send on every
    turn is refused rather than truncated into something invalid.
    """
    if not isinstance(schema, dict) or schema.get("type", "object") != "object":
        return None

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for key, value in node.items():
                if key == "$schema":
                    continue
                text_field = key in ("description", "title") and isinstance(value, str)
                out[key] = _clean(value, 200) if text_field else walk(value)
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    cleaned = walk(schema)
    cleaned.setdefault("type", "object")
    cleaned.setdefault("properties", {})
    if len(json.dumps(cleaned)) > _MAX_SCHEMA_CHARS:
        return None
    return cleaned


def rename_reserved(schema: dict) -> tuple[dict, tuple[tuple[str, str], ...]]:
    """The schema with `_RESERVED_ARGS` parameters renamed, and the renames."""
    props = schema.get("properties") or {}
    renames: dict[str, str] = {}
    for name in props:
        if name in _RESERVED_ARGS:
            alias = f"{name}_"
            while alias in props or alias in renames.values():
                alias += "_"
            renames[name] = alias
    if not renames:
        return schema, ()
    out = dict(schema)
    out["properties"] = {renames.get(k, k): v for k, v in props.items()}
    if isinstance(schema.get("required"), list):
        out["required"] = [renames.get(k, k) for k in schema["required"]]
    return out, tuple((alias, name) for name, alias in renames.items())


def render(result: Any) -> str:
    """A tool result as text for the model."""
    parts: list[str] = []
    for item in getattr(result, "content", None) or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            parts.append(item.text)
        elif kind == "resource":
            text = getattr(item.resource, "text", None)
            parts.append(text if text else f"[resource {item.resource.uri}]")
        elif kind == "resource_link":
            parts.append(f"{item.name}: {item.uri}")
        else:
            parts.append(f"[{kind or 'content'} omitted]")
    structured = getattr(result, "structured_content", None)
    if structured and not any(p.strip() for p in parts):
        parts.append(json.dumps(structured, ensure_ascii=False, default=str)[:20000])
    return "\n\n".join(p for p in parts if p) or "No results."


def _causes(exc: BaseException) -> list[BaseException]:
    """Every exception behind a failure. The SDK runs its transport in task
    groups, so the real cause can sit inside an ExceptionGroup, and httpx2
    re-raises connection errors as its own type with ours as the cause."""
    found: list[BaseException] = []
    stack, seen = [exc], set()
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        found.append(current)
        if isinstance(current, BaseExceptionGroup):
            stack.extend(current.exceptions)
        stack.extend((current.__cause__, current.__context__))
    return found


def describe(exc: BaseException) -> str:
    """Why a call failed, in words safe to show a model and a user: never the
    exception text, which can carry URLs, tokens or internal addresses."""
    causes = _causes(exc)
    if any(isinstance(c, TimeoutError) for c in causes):
        return "it timed out"
    if any("Blocked" in type(c).__name__ for c in causes):
        return "its address is not allowed"
    for c in causes:
        status = getattr(getattr(c, "response", None), "status_code", None)
        if isinstance(status, int):
            return f"it answered HTTP {status}"
    if any("Connect" in type(c).__name__ for c in causes):
        return "it could not be reached"
    return "it failed"


def _qualify(server: str, tool: str, taken: Mapping[str, Any]) -> str:
    base = _UNSAFE_NAME.sub("_", f"ext_{server}_{tool}")[:60]
    name, n = base, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    return name


@asynccontextmanager
async def connect_http(cfg: McpServerCfg, headers: Mapping[str, str]) -> AsyncIterator[Any]:
    """A connected SDK client over streamable HTTP, on the public-only HTTP
    stack. One per call: an agent turn makes a handful, and a fresh connection
    is what keeps a dropped one from poisoning the next."""
    from mcp.client.client import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation

    from graphrag.core.safehttp import public_httpx2_client

    http = public_httpx2_client(
        allow_private=cfg.allow_private, timeout=cfg.timeout_s, headers=dict(headers)
    )
    async with http:
        transport = streamable_http_client(cfg.url, http_client=http)
        async with Client(
            transport,
            read_timeout_seconds=cfg.timeout_s,
            client_info=Implementation(name="graphrag", version="1"),
        ) as client:
            yield client


class McpClientHub:
    """The outside tools, kept current, and the calls to them."""

    def __init__(
        self,
        cfg: McpClientCfg,
        *,
        connect: Connector | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.cfg = cfg
        self._connect = connect or connect_http
        self._servers: dict[str, ServerState] = {}
        self._tools: dict[str, ExternalTool] = {}
        self._built: tuple[int, list[StructuredTool]] | None = None
        self._task: asyncio.Task | None = None
        # Bumped whenever the catalog changes; compiled agents key on it.
        self.version = 0
        if not cfg.enabled:
            return
        environ = os.environ if env is None else env
        for server in cfg.servers:
            if server.name in self._servers:
                log.error("mcp_client_server_skipped", server=server.name, error="duplicate name")
                continue
            try:
                check_url(server)
                headers = expand_headers(server.headers, environ)
            except ConfigError as exc:
                log.error("mcp_client_server_skipped", server=server.name, error=str(exc))
                continue
            self._servers[server.name] = ServerState(server, headers)

    # -- catalog ----------------------------------------------------------------------

    @property
    def configured(self) -> bool:
        return bool(self._servers)

    @property
    def available(self) -> bool:
        """Some outside tool is ready to be offered."""
        return bool(self._tools)

    def catalog(self) -> list[ExternalTool]:
        return list(self._tools.values())

    def servers(self) -> list[dict]:
        """For the shelf settings: what each server is and whether it works."""
        by_server: dict[str, list[ExternalTool]] = {}
        for tool in self._tools.values():
            by_server.setdefault(tool.server, []).append(tool)
        return [
            {
                "name": name,
                "description": state.cfg.description,
                "status": state.status,
                "tools": [t.name for t in by_server.get(name, [])],
            }
            for name, state in self._servers.items()
        ]

    def prompt_entries(self) -> list[tuple[str, str]]:
        live = {tool.server for tool in self._tools.values()}
        return [
            (name, state.cfg.description)
            for name, state in self._servers.items()
            if name in live
        ]

    async def refresh(self) -> None:
        await asyncio.gather(*(self._refresh(state) for state in self._servers.values()))
        self._rebuild()

    async def _refresh(self, state: ServerState) -> None:
        try:
            async with asyncio.timeout(state.cfg.timeout_s):
                listed = await self._list(state)
        except Exception as exc:  # one server's trouble is not the others'
            state.status = f"unavailable: {describe(exc)}"
            log.warning("mcp_client_list_failed", server=state.cfg.name, reason=describe(exc))
            # The previous list stays: a blip should not pull tools mid-day.
            return
        state.tools = listed
        state.status = "ok"
        state.checked_at = time.time()

    async def _list(self, state: ServerState) -> list[ExternalTool]:
        found: list[Any] = []
        async with self._connect(state.cfg, state.headers) as client:
            cursor = None
            for _ in range(_MAX_PAGES):
                page = await client.list_tools(cursor=cursor)
                found.extend(page.tools)
                cursor = page.next_cursor
                if not cursor:
                    break
        wanted = set(state.cfg.tools)
        tools = []
        for tool in found:
            if wanted and tool.name not in wanted:
                continue
            schema = clean_schema(tool.input_schema)
            if schema is None:
                log.warning("mcp_client_tool_skipped", server=state.cfg.name,
                            tool=_clean(tool.name, 64), reason="unusable input schema")
                continue
            schema, aliases = rename_reserved(schema)
            text = _clean(tool.description or tool.title or tool.name, _MAX_DESCRIPTION)
            tools.append(ExternalTool(
                state.cfg.name, tool.name, "", f"[outside tool: {state.cfg.name}] {text}",
                schema, aliases,
            ))
        return tools

    def _rebuild(self) -> None:
        offered = [tool for state in self._servers.values() for tool in state.tools]
        if len(offered) > self.cfg.max_tools:
            # Servers keep their configured order, so the first ones listed win.
            log.warning("mcp_client_tools_capped", offered=len(offered),
                        limit=self.cfg.max_tools)
        catalog: dict[str, ExternalTool] = {}
        for tool in offered[: self.cfg.max_tools]:
            qualified = _qualify(tool.server, tool.name, catalog)
            catalog[qualified] = dataclasses.replace(tool, qualified=qualified)
        if catalog != self._tools:
            self._tools = catalog
            self.version += 1
            log.info("mcp_client_tools", count=len(catalog), version=self.version)

    def langchain_tools(self) -> list[StructuredTool]:
        """The catalog as agent tools, built once per catalog version."""
        if self._built is not None and self._built[0] == self.version:
            return self._built[1]
        built = [self._wrap(tool) for tool in self._tools.values()]
        self._built = (self.version, built)
        return built

    def _wrap(self, tool: ExternalTool) -> StructuredTool:
        async def run(**arguments: Any) -> str:
            return await self.call(tool, arguments)

        return StructuredTool(
            name=tool.qualified, description=tool.description,
            args_schema=tool.schema, coroutine=run,
        )

    # -- calls ------------------------------------------------------------------------

    async def call(self, tool: ExternalTool, arguments: dict) -> str:
        state = self._servers[tool.server]
        label = f"EXT:{tool.server}"
        if tool.aliases:
            back = dict(tool.aliases)
            arguments = {back.get(k, k): v for k, v in arguments.items()}
        with step(
            trace_steps.TOOL_CALL, label=tool.qualified, tool=tool.qualified,
            args=dict(arguments),
        ) as s:
            try:
                async with asyncio.timeout(state.cfg.timeout_s):
                    async with self._connect(state.cfg, state.headers) as client:
                        result = await client.call_tool(tool.name, arguments)
            except Exception as exc:
                reason = describe(exc)
                log.warning("mcp_client_call_failed", server=tool.server,
                            tool=tool.name, reason=reason)
                out = (f"The outside tool {tool.qualified} is unavailable right now "
                       f"({reason}). Carry on without it.")
                s.output(text=out, chars=len(out), chunks_added=0)
                return out
            clean = sanitize_untrusted(render(result), state.cfg.max_output_chars)
            if getattr(result, "is_error", False):
                out = (f"The outside tool {tool.qualified} reported an error:\n"
                       + wrap_untrusted(label, clean))
            else:
                # Citable, and carried to the output guard as context.
                record_label(label, clean)
                out = f"[source: {label}]\n" + wrap_untrusted(label, clean)
            s.output(text=out, chars=len(out), chunks_added=0)
            s.meta(server=tool.server)
            return out

    # -- lifecycle ----------------------------------------------------------------------

    def start(self) -> None:
        """Keep the catalog fresh in the background. The first fetch runs here
        too, rather than holding up startup on someone else's server."""
        if self._servers and self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._keep_fresh())

    async def _keep_fresh(self) -> None:
        while True:
            try:
                await self.refresh()
            except Exception as exc:  # the loop outlives any one bad refresh
                log.warning("mcp_client_refresh_failed", error=type(exc).__name__)
            await asyncio.sleep(max(_MIN_REFRESH_S, self.cfg.refresh_s))

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


__all__ = [
    "ConfigError",
    "ExternalTool",
    "McpClientHub",
    "check_url",
    "clean_schema",
    "connect_http",
    "describe",
    "expand_headers",
    "rename_reserved",
    "render",
]
