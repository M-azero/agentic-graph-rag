"""The LangGraph agent. Wires the chat model + tools into a ReAct loop with
optional Redis-backed multi-turn memory, and exposes a blocking `run` and an
async `arun` that streams to a live channel when one is bound."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
)
from langgraph.errors import ErrorCode, GraphRecursionError
from langgraph.prebuilt import create_react_agent

from graphrag.agent import finish
from graphrag.agent.history import HistoryPrompt, unfinished
from graphrag.agent.live import ANSWER, LiveChannel, active_channel
from graphrag.agent.presets import answer_instruction, canonical_preset
from graphrag.agent.prompts import SYSTEM_PROMPT, external_tools_section
from graphrag.agent.styles import canonical_style
from graphrag.agent.tools import (
    SourceSink,
    ToolContext,
    build_tools,
    collect_sources,
    external_tools_allowed,
    fresh_reading,
)
from graphrag.core.logging import get_logger
from graphrag.core.messages import content_to_text as _text
from graphrag.core.types import AnswerPreset, QueryResult, RetrievedChunk
from graphrag.retrieval.plan import RetrievalPlan, use_plan
from graphrag.trace import step
from graphrag.trace import steps as trace_steps
from graphrag.usage.meter import use_meter

log = get_logger(__name__)

# Compiled agents held per tenant. The reachable space is bounded but no longer
# tiny — eleven presets times four styles times the models a user picks — so
# this is a real LRU rather than a formality. Still cheap to miss: eviction
# costs one recompile of the tools and the graph, nothing that touches a model.
# One preset dominates a given shelf in practice (it is the shelf's default), so
# the working set stays a handful.
_AGENT_CACHE_SIZE = 12


def _postgres_checkpointer(dsn: str, use_async: bool):
    """Durable memory in Postgres — the same database that holds accounts and
    chat history, which lets the deployment run plain Redis instead of
    redis-stack (only the Redis saver needed the RediSearch modules).

    The saver talks to psycopg directly, so it takes a libpq conninfo string,
    not a SQLAlchemy URL (`libpq_dsn` strips the `+driver` marker psycopg
    rejects). Connections are pooled and small: this pool shares Postgres'
    `max_connections` budget with the app's SQLAlchemy engine.
    """
    from graphrag.db.engine import libpq_dsn

    conninfo = libpq_dsn(dsn)
    kwargs = {"autocommit": True, "prepare_threshold": 0}
    if use_async:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        # `open=False`: opening a pool binds it to the running loop, and the
        # API's loop is not this one. The lifespan opens it and awaits setup().
        pool = AsyncConnectionPool(
            conninfo=conninfo, min_size=1, max_size=4, open=False,
            kwargs={**kwargs, "row_factory": dict_row},
        )
        saver = AsyncPostgresSaver(pool)
        saver._graphrag_pool = pool  # the lifespan opens/closes it
        log.info("agent_memory", backend="postgres-async")
        return saver

    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        conninfo=conninfo, min_size=1, max_size=2,
        kwargs={**kwargs, "row_factory": dict_row},
    )
    saver = PostgresSaver(pool)
    saver.setup()
    log.info("agent_memory", backend="postgres")
    return saver


def _redis_supports_checkpoints(redis_url: str) -> bool:
    """Whether this Redis can actually back the saver.

    A reachable Redis is not a usable one. The saver issues `FT.*` and `JSON.*`
    commands, which exist only with the RediSearch and ReJSON modules
    (redis-stack); plain Redis answers "unknown command" — but only at *write*
    time. So a saver built against it looks healthy, and then every checkpoint
    fails, one noisy traceback per turn, while the answers themselves still go
    out. This deployment deliberately runs plain Redis (durable memory lives in
    Postgres), so that path is reachable whenever Postgres is the one that is
    unavailable.

    Probing here turns a permanent write failure into a clean fallback at
    startup. Failure to probe counts as unsupported: the whole point is to stop
    selecting a backend we cannot confirm.
    """
    try:
        import redis

        client = redis.Redis.from_url(redis_url)
        try:
            names = {str(m.get("name", "")).lower() for m in client.module_list()}
        finally:
            client.close()
    except Exception as exc:
        log.warning("redis_module_probe_failed", error=str(exc))
        return False

    has_search = bool(names & {"search", "searchlight"})
    has_json = bool(names & {"json", "rejson"})
    if not (has_search and has_json):
        log.info("redis_lacks_checkpoint_modules", modules=sorted(names))
    return has_search and has_json


def _redis_checkpointer(redis_url: str, use_async: bool):
    """Durable memory in Redis. Needs the RediSearch modules (redis-stack) —
    plain Redis answers FT._LIST with "unknown command" and every checkpoint
    write fails."""
    if not _redis_supports_checkpoints(redis_url):
        # Raised, not returned: `build_checkpointer`'s loop treats an exception
        # as "try the next backend", which is exactly the wanted behaviour.
        raise RuntimeError(
            "Redis has no RediSearch/ReJSON modules; the checkpointer needs "
            "redis-stack. Use the postgres memory backend instead."
        )
    if use_async:
        from langgraph.checkpoint.redis import AsyncRedisSaver

        # `asetup()` is awaited in the API lifespan, on the loop that serves
        # requests — driving it here with asyncio.run() would bind the async
        # client to a loop that closes on the way out.
        saver = AsyncRedisSaver(redis_url=redis_url)
        log.info("agent_memory", backend="redis-async")
        return saver

    from langgraph.checkpoint.redis import RedisSaver

    saver = RedisSaver(redis_url=redis_url)
    saver.setup()
    log.info("agent_memory", backend="redis")
    return saver


def build_checkpointer(
    redis_url: str | None,
    enabled: bool,
    *,
    use_async: bool = False,
    redis_available: bool = True,
    backend: str = "redis",
    database_url: str | None = None,
):
    """Durable agent memory, falling back to in-process memory when no durable
    backend is usable. CLI (sync) and API (async) share one keyspace, so a
    thread started in one is visible to the other.

    The configured `backend` is tried first, then the other durable option.
    Trying both matters because the two stores have opposite prerequisites: the
    Redis saver needs redis-stack's RediSearch modules (plain Redis fails every
    write), while the Postgres saver needs a database URL. A deployment that
    runs plain Redis with Postgres available should get durable memory rather
    than silently losing conversations to an in-process saver.

    `use_async` picks the saver flavor. The API needs the async saver — its
    /query streams over `astream`, which needs `aget_tuple`; the sync saver
    inherits a base that raises NotImplementedError there. The CLI is the mirror
    image: it calls the sync `invoke`, which the async saver refuses. Neither
    flavor covers both, hence the flag.

    Falling back rather than failing is deliberate: memory is a feature, not a
    prerequisite. `redis_available` must be a real connectivity check, because
    the savers connect lazily — constructing one against a dead Redis
    "succeeds" and then every query fails at checkpoint time.
    """
    if not enabled:
        return None

    candidates: list[str] = [backend] + [b for b in ("postgres", "redis") if b != backend]
    for name in candidates:
        try:
            if name == "postgres" and database_url:
                return _postgres_checkpointer(database_url, use_async)
            if name == "redis" and redis_url and redis_available:
                return _redis_checkpointer(redis_url, use_async)
        except Exception as exc:
            # Postgres on Windows is usually the event loop: psycopg's async
            # mode refuses the ProactorEventLoop asyncio defaults to there.
            # Linux (and every container) uses a selector loop and is fine.
            log.warning(f"{name}_checkpointer_unavailable", error=str(exc))

    from langgraph.checkpoint.memory import MemorySaver

    log.info("agent_memory", backend="in-process")
    return MemorySaver()


class AgentSession:
    """One question in flight. Owns the per-query source collector."""

    def __init__(
        self,
        agent,
        question: str,
        config: dict,
        meter: Any = None,
        *,
        plan: RetrievalPlan | None = None,
        sink: SourceSink | None = None,
        model: BaseChatModel | None = None,
        system: str = "",
    ) -> None:
        self._agent = agent
        # The id is given here so that a second try replaces the question in
        # the saved conversation instead of repeating it (see `_arun_agent`).
        self._input = {"messages": [HumanMessage(content=question, id=str(uuid.uuid4()))]}
        self._config = config
        self._meter = meter
        # The agent's own model and system message, for the closing call when
        # a run uses every step it has (see `agent.finish`). Without a model
        # such a run ends as the library ends it.
        self._model = model
        self._system = system
        self._plan = plan
        self._shared_sink = sink
        self._sink: SourceSink | None = None
        self._final: list[RetrievedChunk] = []
        self._final_labels: set[str] = set()
        self._final_graph: list[dict[str, str]] = []

    @contextmanager
    def _collecting(self) -> Iterator[None]:
        """Bind the collector, the retrieval plan and the token meter for one run.

        All three are bound here rather than by the caller because this is the
        code that invokes the agent: LangGraph copies the context at submit time,
        so anything set after this point is invisible inside the tools.

        The meter is bound as well as passed in `config` because the config only
        reaches the graph's own model calls. Retrieval happens *inside* a tool,
        and under a generative reranker that is one model call per candidate —
        billable work the callbacks never saw.
        """
        with (
            collect_sources(self._shared_sink) as sink,
            fresh_reading(),
            use_plan(self._plan),
            use_meter(self._meter),
        ):
            self._sink = sink
            try:
                yield
            finally:
                # Keep the sources readable once the ContextVar is gone: the
                # API reads them off the session after the run returns.
                self._final = sink.chunks
                self._final_labels = sink.labels
                self._final_graph = sink.graph_context
                self._sink = None

    @property
    def sources(self) -> list[RetrievedChunk]:
        """Live while the query runs — the streaming path reads this between
        tokens — and still correct after it finishes."""
        return self._sink.chunks if self._sink is not None else self._final

    @property
    def source_labels(self) -> set[str]:
        """Non-chunk provenances the tools surfaced, same lifetime as `sources`."""
        return self._sink.labels if self._sink is not None else self._final_labels

    @property
    def graph_context(self) -> list[dict[str, str]]:
        """The text behind `source_labels`, same lifetime."""
        return self._sink.graph_context if self._sink is not None else self._final_graph

    @property
    def usage(self) -> tuple[int, int]:
        """(input, output) tokens for this run — (0, 0) when unmetered."""
        return self._meter.totals if self._meter is not None else (0, 0)

    def _shape(self, result) -> QueryResult:
        messages = result["messages"]
        answer = next(
            (_text(m.content) for m in reversed(messages)
             if isinstance(m, AIMessage) and _text(m.content).strip()),
            "",
        )
        tool_calls = [
            {"tool": tc["name"], "args": tc.get("args", {})}
            for m in messages if isinstance(m, AIMessage)
            for tc in (m.tool_calls or [])
        ]
        tokens_in, tokens_out = self.usage
        return QueryResult(
            answer=answer, sources=self.sources, tool_calls=tool_calls,
            source_labels=sorted(self.source_labels),
            graph_context=self.graph_context,
            input_tokens=tokens_in, output_tokens=tokens_out,
        )

    def _question(self) -> str:
        return _text(self._input["messages"][0].content)

    def _traced(self, step_handle, result: QueryResult) -> QueryResult:
        """Record what the loop did, on the way out.

        The ordered tool decisions live here rather than as steps of their own:
        choosing a tool is a field on a message, not work with a start and an
        end, and the calls it leads to are already timed individually.
        """
        step_handle.output(
            answer=result.answer,
            tools=[tc["tool"] for tc in result.tool_calls],
            tool_calls=result.tool_calls,
            sources=len(result.sources),
            labels=result.source_labels,
        )
        step_handle.meta(
            input_tokens=result.input_tokens, output_tokens=result.output_tokens
        )
        return result

    def run(self) -> QueryResult:
        """Blocking run — CLI and scripts. Needs a sync-capable checkpointer."""
        with self._collecting(), step(
            trace_steps.AGENT_RUN, question=self._question()
        ) as s:
            try:
                final = self._run_agent()
            except GraphRecursionError:
                if self._model is None:
                    raise
                final = self._close(self._saved(), s, finish.LIMIT)
            else:
                if self._model is not None and finish.ran_out(final):
                    final = self._close(final, s, finish.GUARD)
            return self._traced(s, self._shape(final))

    async def arun(self) -> QueryResult:
        """Async run — every API path.

        With a live channel bound (see `graphrag.agent.live`) the same run is
        streamed: answer text goes to the channel as the model writes it, and
        the result returned is identical to the non-streaming one, so nothing
        above this — the review loop, citation checks, the output guard — needs
        to know a reader was watching.
        """
        channel = active_channel()
        with self._collecting(), step(
            trace_steps.AGENT_RUN, question=self._question()
        ) as s:
            try:
                final = await self._arun_agent(channel)
            except GraphRecursionError:
                # The even step limit should make this unreachable; kept so
                # that a library change shows up as a closing answer and a log
                # line, not as its error text on the reader's screen.
                if self._model is None:
                    raise
                final = await self._aclose(await self._asaved(), channel, s, finish.LIMIT)
            else:
                if self._model is not None and finish.ran_out(final):
                    final = await self._aclose(final, channel, s, finish.GUARD)
            return self._traced(s, self._shape(final))

    # -- a conversation whose last run was cut off --------------------------------

    def _run_agent(self) -> dict:
        try:
            return self._agent.invoke(self._input, self._config)
        except ValueError as exc:
            gone = self._left_behind(exc, self._saved())
            if not gone:
                raise
        self._agent.update_state(self._config, {"messages": gone}, as_node="agent")
        return self._agent.invoke(self._input, self._config)

    async def _arun_agent(self, channel: LiveChannel | None) -> dict:
        """Run the agent. When it refuses the conversation because an earlier
        run was cut off mid-search, take that run's loose ends out and run
        again. Only then: looking first would read the whole saved
        conversation twice for every question."""
        try:
            return await self._aonce(channel)
        except ValueError as exc:
            gone = self._left_behind(exc, await self._asaved())
            if not gone:
                raise
        await self._agent.aupdate_state(self._config, {"messages": gone}, as_node="agent")
        return await self._aonce(channel)

    async def _aonce(self, channel: LiveChannel | None) -> dict:
        if channel is None:
            return await self._agent.ainvoke(self._input, self._config)
        return await self._astream_into(channel)

    @staticmethod
    def _left_behind(exc: ValueError, saved: dict | None) -> list[RemoveMessage]:
        """What to remove from the saved conversation, when that is what the
        agent objected to."""
        if ErrorCode.INVALID_CHAT_HISTORY.value not in str(exc):
            return []
        gone = unfinished((saved or {}).get("messages") or [])
        log.warning("agent_conversation_mended", messages=len(gone))
        return [RemoveMessage(id=m.id) for m in gone if m.id]

    # -- out of steps (see `agent.finish`) --------------------------------------

    def _closing_prompt(self, final: dict | None, s, cause: str):
        """The run's messages, and the closing call's prompt: None when the
        run did write its answer and the limit only threw it away."""
        messages = list((final or {}).get("messages") or self._input["messages"])
        rounds = sum(1 for m in messages if isinstance(m, AIMessage) and m.tool_calls)
        log.warning(
            "agent_out_of_steps", cause=cause, tool_rounds=rounds, sources=len(self.sources)
        )
        s.meta(out_of_steps=cause)
        if cause == finish.LIMIT and finish.written_answer(messages):
            return messages, None
        passages = finish.evidence_text(self._sink)
        return messages, finish.finish_messages(
            self._system, messages, self._question(), passages
        )

    def _closing_config(self) -> dict:
        # The meter rides along, so the closing call is billed like the rest.
        callbacks = self._config.get("callbacks")
        return {"callbacks": list(callbacks)} if callbacks else {}

    async def _aclose(self, final: dict | None, channel, s, cause: str) -> dict:
        messages, prompt = self._closing_prompt(final, s, cause)
        if prompt is None:
            return {"messages": messages}
        text = await finish.write(self._model, prompt, self._closing_config(), channel)
        messages, reply = finish.with_answer(messages, text)
        await self._asave(reply)
        return {"messages": messages}

    def _close(self, final: dict | None, s, cause: str) -> dict:
        messages, prompt = self._closing_prompt(final, s, cause)
        if prompt is None:
            return {"messages": messages}
        reply = self._model.invoke(prompt, config=self._closing_config())
        messages, answer = finish.with_answer(messages, _text(reply.content))
        self._save(answer)
        return {"messages": messages}

    def _remembers(self) -> bool:
        return getattr(self._agent, "checkpointer", None) is not None

    async def _asaved(self) -> dict | None:
        """The run's last saved state, when the agent keeps one: after a raise
        it is the only record of what the run did."""
        if not self._remembers():
            return None
        try:
            snapshot = await self._agent.aget_state(self._config)
        except Exception as exc:
            log.warning("agent_state_unreadable", error=str(exc)[:200])
            return None
        values = getattr(snapshot, "values", None)
        return values if isinstance(values, dict) and values.get("messages") else None

    def _saved(self) -> dict | None:
        if not self._remembers():
            return None
        try:
            snapshot = self._agent.get_state(self._config)
        except Exception as exc:
            log.warning("agent_state_unreadable", error=str(exc)[:200])
            return None
        values = getattr(snapshot, "values", None)
        return values if isinstance(values, dict) and values.get("messages") else None

    async def _asave(self, reply: AIMessage) -> None:
        """Put the closing answer in the saved conversation, in the stock
        sentence's place, so the next question's history holds what the
        reader was actually told. Best effort: the answer ships either way."""
        if not self._remembers():
            return
        try:
            await self._agent.aupdate_state(
                self._config, {"messages": [reply]}, as_node="agent"
            )
        except Exception as exc:
            log.warning("agent_closing_answer_not_saved", error=str(exc)[:200])

    def _save(self, reply: AIMessage) -> None:
        if not self._remembers():
            return
        try:
            self._agent.update_state(self._config, {"messages": [reply]}, as_node="agent")
        except Exception as exc:
            log.warning("agent_closing_answer_not_saved", error=str(exc)[:200])

    async def _astream_into(self, channel: LiveChannel) -> dict:
        """Run the agent, publishing its answer text, and return the final state.

        Two stream modes at once: `messages` for the tokens, `values` for the
        state after each step — the last of which is exactly what `ainvoke`
        would have returned, so `_shape` sees no difference.

        Text the model writes *before* a tool call is thinking out loud, not the
        answer — `_shape` keeps only the last message. So when a tool result
        arrives after visible text, the channel starts a fresh draft and the
        reader's screen matches what will actually be returned.
        """
        channel.draft(ANSWER)
        final: dict | None = None
        wrote = False
        async for mode, chunk in self._agent.astream(
            self._input, self._config, stream_mode=["messages", "values"]
        ):
            if mode == "values":
                final = chunk
                continue
            msg, _meta = chunk
            if isinstance(msg, ToolMessage):
                if wrote:
                    channel.draft(ANSWER)
                    wrote = False
                continue
            if isinstance(msg, AIMessageChunk):
                for tc in msg.tool_call_chunks or []:
                    if tc.get("name"):
                        channel.tool(tc["name"])
                text = _text(msg.content)
                if text:
                    wrote = True
                    channel.token(text)
        channel.end()
        if final is None:  # an empty graph run; ainvoke would have failed too
            raise RuntimeError("agent produced no state")
        return final


class AgentRunner:
    def __init__(
        self,
        model: BaseChatModel,
        vector,
        hybrid,
        graph,
        embedder,
        checkpointer=None,
        *,
        top_k: int = 8,
        graph_hops: int = 2,
        default_style: str = "detailed",
        default_preset: str = "general",
        max_tool_iterations: int = 6,
        external=None,
    ) -> None:
        self._model = model
        # The operator's outside tools (graphrag.mcp.client.McpClientHub), offered
        # only to runs whose shelf opted in — see `external_tools_allowed`.
        self._external = external
        self._checkpointer = checkpointer
        self._default_style = default_style
        self._default_preset = default_preset
        # One tool iteration is two graph supersteps (agent -> tools), plus one
        # final answer step. This is what bounds a looping agent. Even, 2k + 2,
        # not 2k + 1: under an odd limit the last model call raises even when
        # it answers, and the reader saw the library's error (see
        # `agent.finish`). k tool rounds and an answer still fit.
        self._recursion_limit = 2 * max(1, max_tool_iterations) + 2
        # Built once: every field is tenant-scoped and nothing in it varies per
        # question, so the tools closing over it can be compiled once too.
        self._ctx = ToolContext(
            vector=vector, hybrid=hybrid, graph=graph, embedder=embedder,
            top_k=top_k, graph_hops=graph_hops,
        )
        # key -> (chat model, compiled agent, system message text)
        self._agents: OrderedDict[
            tuple[str, str, int | None, bool, int], tuple[Any, Any, str]
        ] = OrderedDict()

    def _agent_for(
        self,
        preset: str | None,
        style: str | None,
        model: BaseChatModel | None,
        remember: bool = True,
    ):
        """One compiled graph per (preset, style, model, remember), reused across
        questions.

        Compiling is not free — it rebuilds eight StructuredTools and the graph
        every time — and now that the source collector rides in a ContextVar
        there is nothing per-query left to bake in. An `AgentRunner` belongs to
        one `Tenant`, so a compiled agent is never shared across users.

        Keyed on `id(model)` because chat models are neither hashable nor
        cheaply nameable. That is sound here for two reasons: overrides come
        from `Container.chat_model`, which caches one instance per (provider,
        model) pair, and the cache entry holds its own reference to the model —
        so the id stays valid and cannot be recycled onto a different object
        while the entry lives.

        `remember=False` compiles a memoryless variant. A second research pass
        over the same thread would otherwise append the first pass's entire
        ReAct transcript to the user's conversation history *and* resend it on
        every later turn — paying twice for a detour the user never asked for.
        """
        # Both clamps land on their enum, so a caller cannot mint unbounded
        # cache keys out of request input — the preset arrives as a raw string
        # from the request exactly as the style does.
        resolved_style = canonical_style(style or self._default_style)
        resolved_preset = canonical_preset(preset or self._default_preset)
        # Outside tools are part of the compiled graph, so the variant with
        # them is keyed apart, and by catalog version: a server that gains or
        # loses a tool must not leave agents holding the old list.
        external = self._external
        outside = (
            external.langchain_tools()
            if external is not None and external_tools_allowed()
            else []
        )
        key = (
            resolved_preset.value,
            resolved_style.value,
            id(model) if model is not None else None,
            remember,
            external.version if outside else 0,
        )
        cached = self._agents.get(key)
        if cached is not None:
            self._agents.move_to_end(key)
            return cached

        # The answer instruction lives in the system prompt, not the human turn:
        # everything on the system side is ours, everything on the human side is
        # the user's question and nothing else. A preset is picked from a
        # server-side table by enum value, so this stays true of presets too.
        prompt = SYSTEM_PROMPT.format(
            style=answer_instruction(resolved_preset, resolved_style)
        )
        if outside:
            prompt += external_tools_section(external.prompt_entries())
        chat = model or self._model
        tools = build_tools(self._ctx) + outside
        if resolved_preset is AnswerPreset.EXAM:
            # Every past paper at once (graphrag/exams); the cards are bound
            # per run by the caller, so the tool itself does no I/O.
            from graphrag.exams.tool import exam_tool

            tools.append(exam_tool())
        saver = self._checkpointer if remember else None
        # Earlier turns go to the model as question and answer only; see
        # `agent.history`. The saved conversation is unchanged.
        system = HistoryPrompt(prompt)
        try:
            agent = create_react_agent(chat, tools, prompt=system, checkpointer=saver)
        except TypeError:  # older langgraph uses state_modifier
            agent = create_react_agent(
                chat, tools, state_modifier=system, checkpointer=saver
            )

        # Value keeps `chat` alive alongside the agent — that is what makes the
        # id() key safe, so don't reduce this to storing the agent alone. The
        # model and the prompt text also serve a run that uses every step it
        # has: its closing call (see `agent.finish`).
        entry = (chat, agent, prompt)
        self._agents[key] = entry
        while len(self._agents) > _AGENT_CACHE_SIZE:
            self._agents.popitem(last=False)  # evict LRU
        return entry

    async def remember(self, asked: str, answered: str, thread_id: str) -> None:
        """Add a finished turn this agent did not answer to a conversation."""
        if self._checkpointer is None:
            return
        _, agent, _ = self._agent_for(None, None, None)
        try:
            await agent.aupdate_state(
                {"configurable": {"thread_id": thread_id}},
                {"messages": [HumanMessage(content=asked), AIMessage(content=answered)]},
                as_node="agent",
            )
        except Exception as exc:
            log.warning("agent_turn_not_remembered", error=str(exc)[:200])

    def session(
        self,
        question: str,
        style: str | None = None,
        thread_id: str = "default",
        model: BaseChatModel | None = None,
        meter: Any | None = None,
        plan: RetrievalPlan | None = None,
        sink: SourceSink | None = None,
        remember: bool = True,
        preset: str | None = None,
    ) -> AgentSession:
        """One question in flight.

        `preset` picks the job the assistant is doing (see `agent.presets`);
        `plan` sets how much to retrieve for this run; `sink` lets several runs
        accumulate into one citation list (a review loop's second pass must not
        lose the first pass's evidence); `remember=False` keeps a run out of the
        user's conversation history.
        """
        chat, agent, system = self._agent_for(preset, style, model, remember)
        config: dict[str, Any] = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": self._recursion_limit,
        }
        if meter is not None:
            # Scoped to this invocation, which is the point: the checkpointer
            # keeps the whole thread in state, so anything that counted tokens
            # from the final message list would re-charge every earlier turn.
            config["callbacks"] = [meter]
        return AgentSession(
            agent, question, config, meter, plan=plan, sink=sink, model=chat, system=system
        )
