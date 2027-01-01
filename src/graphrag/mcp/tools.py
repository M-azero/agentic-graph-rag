"""The tools a connected AI app can call.

Each one is a thin door onto code the web app already runs, never a second
implementation of it: `ask` is `run_question` (guard, relevance gate, review,
citations, billing), `add_text`/`add_url` are the upload paths with their
quotas, shelves resolve through the same ownership checks. So a question asked
from Claude is screened, scoped and charged exactly like one typed into the
chat.

Two shapes are deliberate:

- `search` and `fetch` follow the contract ChatGPT's deep research and
  company-knowledge features look for (`search(query) → results[id,title,url]`,
  `fetch(id) → id,title,text,url,metadata`). Other clients just see two
  ordinary tools.
- Text from documents is returned sanitized (control characters, chat-template
  tokens) — it is about to enter another model's context, and that model
  should see the document, not a forged turn boundary.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from types import SimpleNamespace
from typing import Any

from fastapi import BackgroundTasks, HTTPException
from limits import parse
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from graphrag.api.deps import AuthUser
from graphrag.core.logging import get_logger
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.mcp.oauth import SCOPE_READ, SCOPE_WRITE
from graphrag.usage import TokenMeter, record_answer_tokens

log = get_logger(__name__)

# All three hints spelled out, even where the spec has a default: ChatGPT reads
# readOnly / destructive / openWorld as required and asks before running a tool
# whose hints are missing.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITES = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)
WRITES_FROM_WEB = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)

_ID = re.compile(r"^(?P<slug>[a-z0-9-]{0,32}|~):(?P<chunk>[A-Za-z0-9_.:\-]{1,128})$")
_STYLES = ("concise", "detailed", "technical", "eli5")
_PAPER_QUESTIONS = "4"  # in a new exam paper, unless the caller says
_background: set[asyncio.Task] = set()


# -- outputs -------------------------------------------------------------------------


class ShelfOut(BaseModel):
    id: str | None = Field(None, description="Pass this, or the name, as `shelf`.")
    name: str
    preset: str
    is_default: bool
    documents: int


class ShelvesOut(BaseModel):
    shelves: list[ShelfOut]


class SearchHit(BaseModel):
    id: str = Field(description="Pass to `fetch` to read the passage in full.")
    title: str
    url: str
    text: str = Field(description="The start of the passage.")


class SearchOut(BaseModel):
    results: list[SearchHit]


class FetchOut(BaseModel):
    id: str
    title: str
    text: str
    url: str
    metadata: dict[str, Any] = {}


class AskSource(BaseModel):
    title: str
    cited: bool
    snippet: str


class AskOut(BaseModel):
    answer: str
    sources: list[AskSource]
    outcome: str = Field(
        description="ok, or why the answer is limited: refused (not in the documents), "
        "off_topic, blocked, flagged or redacted by the safety check."
    )
    shelf: str


class DocumentOut(BaseModel):
    name: str
    status: str
    chunks: int


class DocumentsOut(BaseModel):
    shelf: str
    documents: list[DocumentOut]
    used: int
    limit: int


class JobOut(BaseModel):
    job_id: str
    status: str
    detail: str = ""


class UsageOut(BaseModel):
    limits: dict[str, int]
    usage: dict[str, int]
    own_model_key: str = Field(description="Whether answers run on the user's own model key.")


# -- plumbing --------------------------------------------------------------------------


def caller() -> tuple[AuthUser, list[str], str]:
    token = get_access_token()
    if token is None or not token.subject:
        raise ToolError("Not signed in.")
    claims = token.claims or {}
    user = AuthUser(
        token.subject, claims.get("tenant_id") or token.subject,
        claims.get("role") or "user", claims.get("email") or "",
    )
    return user, list(token.scopes or []), token.client_id or ""


def _reason(exc: HTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("code") or "Request refused.")
    return str(detail)


def _title(source: str) -> str:
    return (source or "document").rsplit("/", 1)[-1]


def _id_for(slug: str, chunk_id: str) -> str:
    return f"{slug or '~'}:{chunk_id}"


async def forget_run(container, tenant_id: str, shelf: str | None, thread: str) -> None:
    """Drop a throwaway run's memory (see `graphrag.agent.memory`)."""
    from graphrag.agent.memory import forget, memory_key

    if not container.settings.agent.memory:
        return
    try:
        saver = container.checkpointer
    except Exception:
        return
    await forget(saver, [memory_key(tenant_id, shelf, thread)])


def _schedule(background: BackgroundTasks) -> None:
    """Run an in-process ingest after the tool returns, as FastAPI would after
    a response. A reference is kept so the task is not collected mid-run."""
    if not background.tasks:
        return
    task = asyncio.get_running_loop().create_task(background())
    _background.add(task)
    task.add_done_callback(_background.discard)


class Tools:
    """The tool bodies, bound to one FastAPI app."""

    def __init__(self, app) -> None:
        self.app = app
        self.names: list[str] = []
        # What `run_question` and the ingest helpers read off a request: only
        # `.app`. A shim, because a tool call is not an HTTP request of ours.
        self.request = SimpleNamespace(app=app)

    @property
    def state(self):
        return self.app.state

    def throttle(self, user: AuthUser) -> None:
        limiter = getattr(self.state, "limiter", None)
        raw = self.state.container.settings.mcp.call_rate_limit
        if limiter is None or not raw:
            return
        if not limiter.limiter.hit(parse(raw), "mcp", str(user.user_id)):
            raise ToolError("Too many requests from this connection. Try again in a minute.")

    async def shelf(self, user: AuthUser, wanted: str | None):
        from graphrag.api.routers.shelves import list_shelves
        from graphrag.shelves import shelf_for_request

        db = self.state.db
        if not wanted or not wanted.strip():
            return await shelf_for_request(db, user, None)
        key = wanted.strip().lower()
        listing = await list_shelves(user=user, db=db)
        for info in listing.shelves:
            if key in {(info.id or "").lower(), info.name.lower(), (info.slug or "").lower()}:
                return await shelf_for_request(db, user, info.id)
        raise ToolError(f"No shelf called {wanted!r}. Call list_shelves to see the user's shelves.")

    async def limits(self, user: AuthUser):
        return await self.state.limits.effective(user.user_id)

    def link(self) -> str:
        mcp = getattr(self.state, "mcp", None)
        urls = getattr(mcp, "urls", None)
        return (urls.app + "/chat") if urls is not None else ""

    # -- read ---------------------------------------------------------------------

    async def list_shelves(self) -> ShelvesOut:
        from graphrag.api.routers.shelves import list_shelves

        user, _, _ = caller()
        self.throttle(user)
        listing = await list_shelves(user=user, db=self.state.db)
        return ShelvesOut(shelves=[
            ShelfOut(id=s.id, name=s.name, preset=s.preset, is_default=s.is_default,
                     documents=s.files)
            for s in listing.shelves
        ])

    async def search(self, query: str, shelf: str | None = None) -> SearchOut:
        user, _, _ = caller()
        self.throttle(user)
        if not query.strip():
            raise ToolError("Give a search query.")
        ref = await self.shelf(user, shelf)
        container = self.state.container
        meter = TokenMeter()
        k = max(1, min(container.settings.mcp.max_search_results, 20))
        chunks = await asyncio.to_thread(
            self.state.query_service.search, query[:2000], k,
            user_id=user.tenant_id, meter=meter, shelf=ref.slug,
        )
        # Retrieval is not free under a generative reranker; charge it like
        # the relevance probe on /query.
        tokens_in, tokens_out = meter.totals
        await record_answer_tokens(
            getattr(self.state, "usage", None), container.redis,
            tenant_id=user.tenant_id, account_id=user.user_id,
            tokens=tokens_out, input_tokens=tokens_in, meta={"via": "mcp", "tool": "search"},
        )
        link = self.link()
        return SearchOut(results=[
            SearchHit(
                id=_id_for(ref.slug, c.chunk_id), title=_title(c.source), url=link,
                text=sanitize_untrusted(c.text, 400),
            )
            for c in chunks if c.chunk_id
        ])

    async def fetch(self, id: str) -> FetchOut:
        user, _, _ = caller()
        self.throttle(user)
        match = _ID.match((id or "").strip())
        if match is None:
            raise ToolError("That is not an id returned by search.")
        slug = "" if match["slug"] == "~" else match["slug"]
        chunk_id = match["chunk"]
        container = self.state.container

        def read():
            # The corpus comes from the caller's own tenant: a forged slug can
            # only ever name one of *their* shelves.
            store = container.tenant(user.tenant_id, slug).graph_store
            found = store.get_chunks([chunk_id])
            if not found:
                return None, [], []
            # Asked separately so "before" and "after" cannot be confused when
            # only one neighbour exists.
            return (
                found[0],
                store.chunk_window([chunk_id], before=1, after=0),
                store.chunk_window([chunk_id], before=0, after=1),
            )

        chunk, before, after = await asyncio.to_thread(read)
        if chunk is None:
            raise ToolError("No passage with that id in the user's documents.")
        passages = [*before, chunk, *after]
        return FetchOut(
            id=id, title=_title(chunk.source),
            text=sanitize_untrusted("\n\n".join(c.text for c in passages), 12000),
            url=self.link(),
            metadata={"source": chunk.source, "shelf": slug or "default",
                      "passages": len(passages)},
        )

    async def ask(
        self, question: str, shelf: str | None = None, style: str | None = None
    ) -> AskOut:
        if not question.strip():
            raise ToolError("Ask a question.")
        return await self._answer(question[:4000], shelf, style)

    async def study(
        self, mode: str, topic: str = "", shelf: str | None = None,
        options: dict | None = None,
    ) -> AskOut:
        """A study command (graphrag/study.py), written by the server and run
        like `ask`."""
        from graphrag.study import COMMANDS

        name = (mode or "").strip().lower()
        # Marking needs the questions, and each call here stands on its own.
        modes = [m for m in COMMANDS if m != "mark"]
        if name not in modes:
            raise ToolError("mode must be one of: " + ", ".join(modes))
        given = {k: v for k, v in (options or {}).items() if v}
        if name in ("mock", "test"):
            # Every question is written and solved again while the app waits,
            # and apps give up on a tool after a minute or so.
            given.setdefault("count", _PAPER_QUESTIONS)
        return await self._answer(
            "", shelf, None, command=name, topic=topic, options=given,
        )

    async def _answer(
        self, question: str, shelf: str | None, style: str | None,
        *, command: str | None = None, topic: str = "", options: dict | None = None,
    ) -> AskOut:
        from graphrag.api.routers.query import (
            choose_model,
            guard_context,
            outside_tools,
            run_question,
            shelf_exam_cards,
        )
        from graphrag.limits import charge_message
        from graphrag.study import study_request

        user, _, client_id = caller()
        self.throttle(user)
        ref = await self.shelf(user, shelf)
        preset, focus, meta = ref.preset, None, {"via": "mcp", "client": client_id[:64]}
        job = None
        if command:
            study = study_request(command, topic, options, ref.preset)
            question, focus, preset, job = study.question, study.focus, study.preset, study.job
            meta["command"] = command
        state = self.state
        container = state.container
        try:
            await charge_message(state, user, state.limits)
            chosen = await choose_model(self.request, container, user, None)
        except HTTPException as exc:
            raise ToolError(_reason(exc)) from None
        guard_ctx = await guard_context(container, state.db, user, ref, None)
        external = await outside_tools(container, state.db, user, ref)
        cards = await shelf_exam_cards(state.db, user, ref.slug) if preset == "exam" else None
        # Its own throwaway thread: the calling app keeps the conversation, and
        # nothing asked here lands in a web chat. Forgotten once answered.
        thread = f"mcp-{uuid.uuid4().hex[:12]}"
        try:
            done = await run_question(
                request=self.request, container=container, service=state.query_service,
                user=user, question=question,
                style=style if style in _STYLES else "detailed",
                preset=preset, shelf=ref.slug,
                thread_id=thread,
                model=chosen.model, model_name=chosen.name,
                meta=meta,
                guard_ctx=guard_ctx, own_key=chosen.own_key, external_tools=external,
                focus=focus, exam_cards=cards, job=job,
            )
        except HTTPException as exc:
            raise ToolError(_reason(exc)) from None
        except Exception as exc:  # the provider's words, never a stack trace
            from graphrag.byok import ByokProviderError

            if isinstance(exc, ByokProviderError):
                raise ToolError(str(exc)) from None
            raise
        finally:
            await forget_run(container, user.tenant_id, ref.slug, thread)
        cited = done.cited
        from graphrag.agent.review.citations import source_key

        return AskOut(
            answer=done.answer,
            sources=[
                AskSource(title=_title(c.source), cited=source_key(c.source) in cited,
                          snippet=sanitize_untrusted(c.text, 300))
                for c in done.sources[:8]
            ],
            outcome=done.outcome,
            shelf=ref.name,
        )

    async def list_documents(self, shelf: str | None = None) -> DocumentsOut:
        from graphrag.api.routers.ingest import list_files

        user, _, _ = caller()
        self.throttle(user)
        ref = await self.shelf(user, shelf)
        listing = await list_files(
            shelf_id=ref.id and str(ref.id), user=user, limits=await self.limits(user),
            db=self.state.db,
        )
        return DocumentsOut(
            shelf=ref.name,
            documents=[DocumentOut(name=f.name, status=f.status, chunks=f.chunks)
                       for f in listing.files],
            used=listing.used, limit=listing.limit,
        )

    async def ingest_status(self, job_id: str) -> JobOut:
        user, _, _ = caller()
        self.throttle(user)
        job = await asyncio.to_thread(
            self.state.job_store.get, (job_id or "").strip()[:32], owner=user.tenant_id
        )
        if job is None:
            raise ToolError("No such job for this account.")
        data = job.public()
        return JobOut(job_id=data.get("job_id", job_id), status=data.get("status", ""),
                      detail=str(data.get("detail") or "")[:500])

    async def usage(self) -> UsageOut:
        user, _, _ = caller()
        self.throttle(user)
        effective = await self.limits(user)
        snapshot = await self.state.limits.usage_snapshot(user.user_id)
        byok = getattr(self.state, "byok", None)
        own = bool(byok is not None and await byok.is_active(user.user_id))
        return UsageOut(limits=effective.as_dict(), usage=snapshot,
                        own_model_key="on" if own else "off")

    # -- write ----------------------------------------------------------------------

    def _need_write(self, scopes: list[str]) -> None:
        if SCOPE_WRITE not in scopes:
            raise ToolError(
                "This connection can read but not add documents. To allow it, the user "
                "can reconnect the app and tick “Also let it add documents”."
            )

    async def add_text(self, title: str, text: str, shelf: str | None = None) -> JobOut:
        from graphrag.api.routers.ingest import accept_bytes

        user, scopes, _ = caller()
        self.throttle(user)
        self._need_write(scopes)
        if not text.strip():
            raise ToolError("There is no text to add.")
        ref = await self.shelf(user, shelf)
        clean = " ".join((title or "").split())[:120] or "Note"
        filename = (re.sub(r"[^A-Za-z0-9 _.-]", "", clean).strip() or "note")[:80] + ".md"
        data = f"# {clean}\n\n{text}".encode()
        background = BackgroundTasks()
        state = self.state
        try:
            queued = await accept_bytes(
                self.request, background, state.container, state.job_store, user,
                await self.limits(user), state.db, ref, filename, data,
            )
        except HTTPException as exc:
            raise ToolError(_reason(exc)) from None
        _schedule(background)
        return JobOut(job_id=queued.job_id, status=queued.status,
                      detail=f"Adding {filename} to {ref.name}. Check with ingest_status.")

    async def add_url(self, url: str, shelf: str | None = None) -> JobOut:
        from graphrag.api.routers.ingest import accept_url

        user, scopes, _ = caller()
        self.throttle(user)
        self._need_write(scopes)
        link = (url or "").strip()
        if not link.startswith(("http://", "https://")):
            raise ToolError("Give an http(s) URL.")
        ref = await self.shelf(user, shelf)
        background = BackgroundTasks()
        state = self.state
        try:
            queued = await accept_url(
                self.request, background, state.container, state.job_store, user,
                await self.limits(user), state.db, ref, link,
            )
        except HTTPException as exc:
            raise ToolError(_reason(exc)) from None
        _schedule(background)
        return JobOut(job_id=queued.job_id, status=queued.status,
                      detail=f"Fetching it into {ref.name}. Check with ingest_status.")


def plain_schema(schema: dict[str, Any] | None) -> dict[str, Any] | None:
    """The same JSON Schema in its plainest spelling: `$ref`s inlined (and
    `$defs` dropped), and `anyOf: [X, null]` folded into `type: [X, "null"]`.

    Both spellings are valid, and Claude reads either; but the referenced form
    is the part of JSON Schema clients most often get wrong, and ChatGPT has
    been seen connecting to a server, listing its tools and then never calling
    one. A tool list nobody can misread removes one suspect for good."""
    if schema is None:
        return None
    defs = schema.get("$defs", {})

    def walk(node: Any, seen: tuple[str, ...] = ()) -> Any:
        if isinstance(node, list):
            return [walk(item, seen) for item in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.removeprefix("#/$defs/")
            if name in seen or name not in defs:  # a cycle, or a dangling ref: leave it
                return node
            merged = {**defs[name], **{k: v for k, v in node.items() if k != "$ref"}}
            return walk(merged, (*seen, name))
        out = {k: walk(v, seen) for k, v in node.items() if k != "$defs"}
        options = out.get("anyOf")
        if isinstance(options, list) and len(options) == 2 and {"type": "null"} in options:
            other = next(o for o in options if o != {"type": "null"})
            if isinstance(other, dict) and isinstance(other.get("type"), str):
                del out["anyOf"]
                out = {**other, **out, "type": [other["type"], "null"]}
        return out

    return walk(schema)


def _scheme(*scopes: str) -> dict[str, Any]:
    """How a tool is reached, in the shape ChatGPT reads from a tool's `_meta`:
    every tool here needs the user's own OAuth grant (or API key)."""
    return {"securitySchemes": [{"type": "oauth2", "scopes": list(scopes)}]}


def register(server, app) -> Tools:
    """Attach every tool to `server`, bound to `app`.

    Optional arguments are plain strings defaulting to "" rather than
    `str | None`: the schema then says `"type": "string"` and nothing else,
    and an empty value means "use the default" exactly as a missing one does."""
    tools = Tools(app)

    def tool(name: str, title: str, annotations: ToolAnnotations, busy: str, done: str):
        tools.names.append(name)
        scopes = (SCOPE_READ,) if annotations.read_only_hint else (SCOPE_READ, SCOPE_WRITE)
        meta = {
            **_scheme(*scopes),
            # The status line ChatGPT shows while the tool runs, and after.
            "openai/toolInvocation/invoking": busy,
            "openai/toolInvocation/invoked": done,
        }
        return server.tool(name=name, title=title, annotations=annotations, meta=meta)

    @tool("list_shelves", "List shelves", READ_ONLY, "Listing shelves", "Listed shelves")
    async def list_shelves() -> ShelvesOut:
        """The user's shelves — separate collections of their documents, each with
        its own knowledge graph — default first. Pass a shelf's name to the other
        tools to work in it; leave it out to use the default shelf."""
        return await tools.list_shelves()

    @tool("search", "Search documents", READ_ONLY, "Searching your documents", "Searched")
    async def search(query: str, shelf: str = "") -> SearchOut:
        """Find passages in the user's documents that match a query. Returns ids
        to pass to `fetch` for the full text. Use `ask` instead for a written
        answer with citations."""
        return await tools.search(query, shelf or None)

    @tool("fetch", "Read a passage", READ_ONLY, "Reading the passage", "Read the passage")
    async def fetch(id: str) -> FetchOut:
        """Read one passage in full, with the passages around it, by an id that
        `search` returned."""
        return await tools.fetch(id)

    @tool("ask", "Ask your documents", READ_ONLY, "Asking your documents", "Answered")
    async def ask(question: str, shelf: str = "", style: str = "") -> AskOut:
        """Answer a question from the user's own documents, with citations. Uses
        hybrid graph + vector retrieval and a research agent; if the documents do
        not cover the question it says so instead of guessing. `style`: concise,
        detailed (default), technical or eli5."""
        return await tools.ask(question, shelf or None, style or None)

    @tool("study", "Study from your documents", READ_ONLY, "Preparing study material",
          "Ready")
    async def study(
        mode: str, topic: str = "", shelf: str = "", count: str = "", format: str = "",
        difficulty: str = "", style: str = "",
    ) -> AskOut:
        """Study material written from the user's documents, with citations.
        `mode`: quiz, solve (problems to work out on paper, with circuits,
        tables and graphs), test (a practice exam on the course), mock (a new
        exam in the style of the past papers), flashcards (a Front | Back |
        Source table), summary, explain, plan (a study plan), exam (patterns in
        past exam papers, lecturer by lecturer) or predict (likely exam
        questions, with reasons). `topic`: what to cover, or a lecturer or
        course for exam, predict and mock; empty for the whole shelf. `count`:
        how many questions or cards; an exam takes 15 to 30 seconds for each.
        `format` (quiz): mcq, truefalse, fill, matching, ordering, short, long,
        calc, case, mistake or mixed (default). `difficulty`: easy, medium,
        hard or mixed. `style` (test and mock): classical (default, worked on
        paper), past (like the past papers), mixed or mcq. Show the result to
        the user as it is. Solutions are in the quotes starting "Answer:", so
        offer to hide them. Blocks marked circuit, logic, plot or network
        describe a drawing: redraw it, or show the block."""
        return await tools.study(
            mode, topic, shelf or None,
            {"count": count, "format": format, "difficulty": difficulty, "style": style},
        )

    @tool("list_documents", "List documents", READ_ONLY, "Listing documents", "Listed documents")
    async def list_documents(shelf: str = "") -> DocumentsOut:
        """The documents on a shelf, with their processing status."""
        return await tools.list_documents(shelf or None)

    @tool("ingest_status", "Check an import", READ_ONLY, "Checking the import", "Checked")
    async def ingest_status(job_id: str) -> JobOut:
        """Progress of a document being added (from add_text or add_url)."""
        return await tools.ingest_status(job_id)

    @tool("usage", "Usage and limits", READ_ONLY, "Checking usage", "Checked usage")
    async def usage() -> UsageOut:
        """The user's allowances and what they have used today and this month."""
        return await tools.usage()

    @tool("add_text", "Add text as a document", WRITES, "Saving to your shelf", "Saved")
    async def add_text(title: str, text: str, shelf: str = "") -> JobOut:
        """Save text (notes, a pasted article, a summary) as a new document on a
        shelf, so later questions can draw on it. Needs a connection allowed to
        add documents."""
        return await tools.add_text(title, text, shelf or None)

    @tool("add_url", "Add a web page or file by URL", WRITES_FROM_WEB, "Fetching the page",
          "Fetched")
    async def add_url(url: str, shelf: str = "") -> JobOut:
        """Fetch a public web page or document (PDF, DOCX, …) by URL and add it to
        a shelf. Needs a connection allowed to add documents."""
        return await tools.add_url(url, shelf or None)

    plain_tool_schemas(server)
    return tools


def plain_tool_schemas(server) -> None:
    """Rewrite every registered tool's published schemas with `plain_schema`.

    Only the published dictionaries change: arguments are still validated by
    the SDK's argument model and results by the return type's pydantic model,
    neither of which reads these dicts."""
    for info in server._tool_manager.list_tools():  # no public accessor
        info.parameters = plain_schema(info.parameters) or info.parameters
        if info.fn_metadata.output_schema is not None:
            info.fn_metadata.output_schema = plain_schema(info.fn_metadata.output_schema)


__all__ = ["Tools", "plain_schema", "plain_tool_schemas", "register"]
