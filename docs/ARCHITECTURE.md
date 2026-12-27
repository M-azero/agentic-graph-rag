# Architecture

This document explains how the system is put together and, more importantly,
*why* it is put together that way. Read it top to bottom once; after that the code
should be self-explanatory.

## The core idea

Plain RAG embeds your documents and, at query time, returns the chunks whose
vectors are closest to the question. That works well until the answer depends on
a *relationship* rather than a *similarity* — "how are A and B connected?",
"what did the person who founded X do before?". Those questions need a graph.

This project keeps both representations of your data:

- a **vector index** for "find text that means roughly this", and
- a **knowledge graph** of entities and typed relationships for "follow the
  connections".

An **agent** sits on top and decides, per question, which to use — often both.

## The layers

Each arrow is an interface. Swapping an implementation (a different LLM, a
different store) means writing one adapter, not touching the layers around it.

```
  HTTP  ─────────────  FastAPI  (/query /search /ingest /compare + /docs)
                          │
  Agent ─────────────  LangGraph loop + tools  (the model chooses tools)
                          │
  Retrieval ─────────  Hybrid = vector ⊕ graph ⊕ keyword → RRF → rerank
        ┌─────────────────┼──────────────────┐
        │                 │                  │
  Embeddings         LLM providers       Storage
  (local | API)      (local | API)       GraphStore + VectorStore  → Neo4j
        ▲
  Ingestion:  load → chunk → embed → extract entities/relations → store
```

## Ingestion, step by step

1. **Load.** A loader turns a file into plain text. Images and scanned PDFs go
   through **OCR** first (a small vision model — Gemma 4 locally, Gemini in the
   cloud — reads the text out of the picture).
2. **Chunk.** Text is split into retrievable pieces. The chunker uses the
   *embedding model's own tokenizer* to measure size, so a chunk never exceeds
   what the embedder can encode. (See `docs/CONFIGURATION.md` → chunking.)
3. **Embed.** Each chunk becomes a vector. Vectors are cached in Redis so
   re-ingesting the same text is free.
4. **Extract.** The LLM reads each chunk and pulls out entities and the typed
   relationships between them. These become nodes and edges in Neo4j, and each
   chunk is linked to the entities it mentions (`Chunk -[:MENTIONS]-> Entity`).
   Extraction calls run concurrently (`ingestion.max_concurrency`); the
   resulting writes go to Neo4j batched per document, not per chunk.
5. **Store.** Chunk vectors live on `:Chunk` nodes with a native Neo4j vector
   index (or in the file-backed `local` store); entities and relations form the
   graph. One database holds both, so going from a matched chunk to its entities
   is a single hop.
6. **Enrich.** Once the document is stored, two passes run: **entity resolution**
   merges duplicates the per-chunk extractor couldn't ("Acme" / "Acme Robotics"),
   and **community detection** clusters the graph and LLM-summarizes each cluster.
   Those summaries answer whole-corpus questions that no single chunk can, via the
   agent's `global_search` tool. Clusters the new document did not change keep
   their summaries; only new or changed ones cost an LLM call.

Every node carries a `corpus` tag and every constraint, index, read, and write is
keyed on it — that (not a shared bare key) is what keeps one tenant's entities and
answers out of another's.

## Answering a question

Before anything is retrieved, three checks run side by side on the message:
the input guard (is it an attack?), the **router** (what kind of message is
it?), and the relevance gate's probe (do the documents cover it?).

The router (`agent/router.py`) is one small call on the deployment's model. It
reads the message, the last few turns and a profile of the shelf, and decides:

| Route | What happens |
| --- | --- |
| `chat`: greetings, thanks, questions about the assistant | The router's own short reply is the answer. Nothing is retrieved. |
| `out_of_scope`: poems, code, live news, anything plainly unrelated | A polite decline that suggests what to ask instead, but only if the probe finds nothing either. If the documents match, it is a document question. |
| `documents`: anything the documents might answer, including follow-ups and questions about the files as a whole | On to the gate and the agent. |

This split is what lets the assistant hold a normal conversation without
becoming an open chatbot. Before it, every message went through the gate, so
"hi" was refused as not covered by the knowledge base. A follow-up such as "and
the second one?" was probed as typed, matched nothing, and was refused. The
router rewrites a follow-up into a standalone question, and the gate probes with
that.

The router reads only a short profile of the shelf, so it cannot know
everything the documents contain. Run over the eval suite with its first prompt,
it called 11 of 45 document questions unrelated: "When is Lab 4 due?" was asked
of a course whose profile never mentions labs. So "unrelated" is only a
suggestion. A request is declined only when the probe also finds nothing, and
then it gets the router's friendlier reply instead of the gate's refusal. Small
talk needs no such check, because nothing in the documents answers "hi". When it
is unsure, the router chooses `documents`. If it fails or is switched off
(`router.enabled`), every message is a document question, exactly as before.

Then, for a document question:

1. The agent receives the question plus a style instruction.
2. It picks tools. `hybrid_search` is the default; `graph_neighbors` /
   `expand_subgraph` follow relationships; `compare` gathers evidence about
   several subjects at once. Tool descriptions live in `agent/tools.py`.
3. Every tool records the exact chunks it surfaced, so the API can return
   precise sources alongside the answer.
4. **Hybrid retrieval** runs vector, graph-augmented, and keyword search
   concurrently (a thread apiece), fuses the three rankings with Reciprocal Rank
   Fusion (which needs no comparable scores), then a reranker orders the
   finalists. Graph-augmented retrieval doesn't just re-find the seed entities —
   it follows relationships out to `graph_hops` and scores chunks by graph
   distance.
5. The agent writes the answer in the requested style, citing sources.

Multi-turn memory is handled by a LangGraph checkpointer keyed on a `thread_id`
(Redis-backed when reachable, in-process otherwise). The API and CLI use the
async and sync saver flavors respectively over one keyspace — the async one is
required because `/query` streams over `astream`. The streaming path also emits
`tool` events as the agent picks strategies, so the UI can show activity instead
of sitting silent through retrieval.

The answer itself streams token by token (`api/streaming.py`, fed by the live
channel in `agent/live.py`), alongside `step` events from the run's tracer. The
whole run still executes as one task, and the output guard still rules on the
complete answer: one `final` event then carries the text that stands, and it
always wins over what was streamed. A blocked draft is retracted on screen and a
redacted one is rewritten; the transcript stores only the final text. Because a
reader may glimpse a draft the guard later withdraws, anything shaped like an
e-mail address or a credential is masked before it leaves the process.

**An unsupported answer is corrected, not withheld.** The output guard's
groundedness judge can block an answer whose statements the evidence does not
support. Harmful content and a leaked system prompt are always withheld. A
block for groundedness alone is handled by `safety.ungrounded`:

- `repair` (the default): one pass of the answering model gets the evidence,
  the answer and the judge's list of unsupported statements, and removes or
  corrects those statements (`agent/review/repair.py`). The guard then screens
  the corrected answer again.
- `flag`: the answer is kept and marked for the reader to check.
- `block`: the answer is withheld.

The judge is sent the evidence the answer cites first. It is cut to the judge's
own reading limits (`safety.judge_doc_chars`, `judge_total_chars`, which must
match the guard policy), so nothing is truncated without notice on the guard's
side.

Groundedness can only be judged against evidence. With none to send (the
router's own replies, or an answer for which nothing was retrieved), a block
that rests on groundedness alone becomes a flag. The guard's judge had scored
the router's polite decline of "Who won the 2022 World Cup?" as 1.00
ungrounded, though its prompt says to score 0 without documents, and the reader
got "Sorry, I can't help with that request." The bundled guard now drops that
score itself (`integrations/guardrails/guardrails/pipeline.py`), and the app
checks again in case it runs against an older guard. The router's replies also
pass when the only other objection is "off topic", since declining an
unrelated request is off-topic by definition. Harm, a leaked prompt and
personal data still block them.

## Observing a run — the pipeline inspector

The retrieval path is deep: the work happens inside a compiled LangGraph that
outlives the query, several thread pools down (three retrieval legs, then a
rerank pool). Three per-run values already reach into that depth through
`ContextVar`s — the source collector (`agent/tools.py`), the retrieval plan
(`retrieval/plan.py`), and the token meter (`usage/meter.py`) — because every
fan-out point copies the context. The **step recorder** (`graphrag.trace`) is a
fourth of the same kind.

- **`trace/recorder.py`** — a `Tracer` bound with `use_tracer()`, exactly like
  the meter. `step(name, …)` is a context manager that records a block's input,
  output, timing, and status. With no tracer bound it yields a null handle and
  costs one `ContextVar` read, so the ordinary query path is untouched — that is
  the property that lets the instrumentation live on the hot path. The parent of
  each step travels in its own `ContextVar`, so the three concurrent retrieval
  legs nest under the tool call that spawned them rather than under each other.
- **`trace/steps.py`** — the block registry: one table of names, labels, and the
  source file each lives in. Instrumentation emits these names and
  `GET /trace/pipelines` serves the diagram built from the same table, so the
  picture cannot drift from the code (a unit test walks the source to enforce it).
- **`trace/store.py`** — finished traces in Redis with a TTL, a bounded
  in-process fallback, owner-scoped reads. A mirror of `jobs.py`, and for the
  same reason: an ingest may run in a separate worker process, so its trace has
  to travel through a shared store rather than live in the API's memory.

`api/routers/trace.py` runs a real query with a tracer bound and streams the
steps as Server-Sent Events, then one `answer` event **after the output guard
has cleared it** — the inspector shows the answer only once it stands, while
Chat streams drafts under the stream-then-retract rule described above. A
traced run goes through the same quota enforcement and token accounting as `/query`; it is a real request,
not a simulation. Ingestion runs off the request and is traced under its job id;
`GET /ingest/{job_id}/events` follows that trace and streams its steps while the
job runs, and the page reads the finished record back. `trace.enabled: false`
returns 404 for the whole surface and binds no tracer.

## Why these choices

- **Neo4j as the default store** — mature Cypher, a native vector index, and
  full-text search in one engine, so graph + vectors don't need two systems.
  It's behind a `GraphStore`/`VectorStore` interface, so an embedded backend can
  be added without touching retrieval.
- **LangGraph + LangChain integrations** — one `bind_tools` interface across
  Ollama, Claude, OpenAI, and Gemini is what makes "swap local ↔ API" a
  one-line config change. The trade-off is a heavier dependency; the domain
  layer stays framework-free so we're not locked in.
- **A composition root (`container.py`)** — all wiring in one place, lazily
  built. Nothing constructs its own dependencies, which keeps everything
  testable and swappable.

## Multi-user & memory

Each user has an **isolated knowledge base**, but that isolation is deliberately
cheap. The design splits into two objects:

- **`Container`** — the composition root, holding the *heavy, shared* singletons:
  the embedding model, the reranker model, the LLM client, the Neo4j driver, and
  Redis. Built once for the whole process.
- **`Tenant`** — a *lightweight, per-user* view. It binds thin store / retriever /
  agent wrappers to that user's namespace while **reusing the container's shared
  models**.

That split is the memory optimization: N users cost N sets of small wrappers, not
N copies of the models (which are what actually consume RAM/VRAM). The tenant
cache is an LRU bounded by `tenancy.max_active_tenants` — evicting a tenant frees
only wrappers; the models stay resident.

**How isolation works.** By default, every node a user ingests is tagged with a
`corpus`, and every query filters on it — so one Neo4j database
(Community-friendly) cleanly separates users. Set
`tenancy.per_tenant_database: true` to instead give each user a real Neo4j
database (Enterprise). Conversation memory threads are namespaced
`"{corpus}:{thread}"`, so history never leaks across accounts.

## Shelves — one account, several knowledge bases

A maths textbook and a programming manual are two subjects, not one corpus. Left
in the same namespace they actively corrupt each other: entity resolution merges
the "function" of each into a single node, community summaries describe an
incoherent blend of both, and graph traversal walks from integration into
closures. A **shelf** is the boundary that prevents it — and it reuses the
boundary already there rather than adding a second one:

```
corpus = tenant_id                  # the default shelf
corpus = tenant_id + "." + slug     # every other shelf
```

That one line is the whole mechanism. Neo4j's `(corpus, key)` constraints, the
DuckDB filename, and the checkpointer's thread namespace all key on the corpus
string, so each shelf gets its own entities, its own community summaries, its own
vector file and its own conversation memory — with no changes to a single Cypher
query.

Two properties are load-bearing:

- **The separator is a dot**, because `sanitize_user` and `sanitize_slug` both
  strip it. Neither a tenant id nor a slug can contain one, so `{tenant}.{slug}`
  is unambiguous. A dash would not have been: tenant ids legitimately contain
  dashes, so `alice-1-b-2` could be read as two different (tenant, shelf) pairs.
- **The default shelf's slug is empty**, so its corpus is the bare tenant id —
  which is exactly where everything ingested before shelves existed already
  lives. The migration therefore moves no data at all; it gives a name to what is
  already in place.

A question searches **one** shelf. Which one comes from the conversation, not the
request: a thread is pinned to its shelf at creation and the server reads
`Thread.shelf_id` on every turn, because the agent's memory for that thread is
keyed on the shelf's corpus — a thread that moved would lose its history and
start citing passages its own transcript never mentioned.

Quotas stay **per account**. Files and storage are counted over all shelves by
the query that reserves the slot; the chunk ceiling needs more care, since
`IngestPipeline._check_capacity` can only count the corpus it is writing to. The
API closes that by passing `max_chunks` already reduced by what the user's other
shelves hold, which makes the pipeline's per-corpus check equivalent to the
per-account rule. Otherwise four shelves would buy four times the allowance.

## Presets — ten jobs over the same retrieval

`SYSTEM_PROMPT` has exactly one substitution point, `{style}`, and it is filled
server-side from an enum. A **preset** fills that same slot with a working
method instead of a phrasing: what a finance question needs surfaced (figures
with their period and units, and never arithmetic of your own) is not what a
teaching question needs (build up from the definition, one flagged analogy).

The text lives in **`prompts/*.md`**, not in Python. Prompts are content: they
get revised far more often than the code around them, they are the thing a
non-Python reader most needs access to, and a diff of one should not be a diff
of a source file. The directory is resolved exactly as `configs/` is (checkout,
else cwd, else `GRAPHRAG_PROMPT_DIR`, which the image pins), read once and
cached — a prompt changing under a running process would mean two questions in
one conversation answered under different instructions.

Presets are chosen in the composer and stored as each shelf's default, so opening
the maths shelf selects Study without anyone re-picking it. Three properties keep
them safe to put inside a hardened prompt:

- **Server-side only.** A request names a preset *id*; `canonical_preset` clamps
  it to the enum before anything is looked up, so request text never reaches the
  prompt — and the clamp doubles as the agent cache key, so junk cannot mint
  entries.
- **They narrow, never widen.** No preset grants outside knowledge, relaxes the
  citation requirement, or offers an escape from the closed-domain refusal.
  `test_presets.py` asserts this against a list of permissive phrasings, because
  it is the tempting edit — telling the finance preset to "calculate the ratio"
  would quietly undo the contract above it.
- **`general` still carries `AnswerStyle`.** Its body ends on a
  `## Length and register` heading with nothing under it, and the style
  instruction is what goes there — so a caller that sends no preset (the CLI, an
  API key holder, an older UI build) still gets style-controlled phrasing
  exactly as before.

A job preset *replaces* the style instruction rather than stacking on it. Both
control the same axis, and "thorough, explain the reasoning" alongside "tight
bullets, front-loaded" is a contradiction the model resolves at random.

**The cost is real.** A preset body is ~550-650 tokens, and the agent's tool loop
resends the system prompt every turn — so a preset adds roughly 2-4k prompt
tokens to a question, against the ~10k a question already costs. The token
quotas in `db/models.GlobalLimit` were sized before this; a deployment that runs
close to them should expect to raise them.

**Request routing.** The API reads `X-User-Id`; `Container.tenant(user)` resolves
(and lazily prepares) that user's namespace, reusing the shared models. The CLI
takes `--user`; the UI has a user picker.

## Deployment — one command, end to end

`docker compose up` starts the services that form the whole workflow:

```
                    proxy (Caddy, TLS on 80/443)
                      │  /api/*   → api:8000
                      │  /admin/* → /srv/admin   (admin console SPA)
neo4j ─┐              │  /*       → /srv/app     (chat SPA)
redis ─┼─▶ api ◀──────┘
       │   (FastAPI)
       ├─▶ worker  (Arq — runs ingestion off the API, resource-capped)
       └── ollama  (optional, `local` profile — runs open models)
```

The **proxy** is the public entrypoint and the only container the network can
reach. It terminates TLS (automatic Let's Encrypt for a real domain,
self-signed for `localhost`), forwards `/api/*` to the API with response
buffering off so SSE streams, and serves both web apps' static files itself —
they are built into its image by `docker/Dockerfile.proxy`. Because everything
shares one origin, CORS isn't needed in that path and one session cookie
covers both apps without being widened to a domain scope.

Ingestion is **queued**: an upload enqueues a job on Redis, the `worker` picks it
up and runs the (blocking) embed + graph-extraction pipeline, and job status is
written back to Redis for the API to poll. That keeps the API responsive and puts
the heavy CPU/RAM work in a container you cap independently (`WORKER_MEM_LIMIT`,
`GRAPHRAG_WORKER_CONCURRENCY`). Every container has RAM/CPU limits set from `.env`.

The ordering is health-gated, so "the UI is up" means "the stack is up":

- `neo4j` and `redis` expose healthchecks; `api` waits for both to be healthy
  before starting.
- `api` exposes its own healthcheck (`/health`); `proxy` waits for `api` to be
  healthy. Its `start_period` is generous because the first request may download
  local models.

**Two web apps, one origin.** `frontend/` is the chat app served at `/`;
`admin/` is the operator console served at `/admin`. They are independent npm
projects with no shared code — the console has its own small API client
covering only the endpoints it calls, and its own components. They share the
CSS-variable token palette (duplicated, deliberately) so they read as one
product while remaining separately buildable and separately deployable.

Both are built into the proxy image and served as static files; navigating
between them is a full page load, which is what keeps the admin bundle out of
the end-user one. Everything a user needs is in the browser:

- a **status bar** that polls `/ready` and shows API / Neo4j / Redis health,
- a **drag-and-drop upload** that runs the ingest pipeline and streams per-file
  progress stage by stage (read, chunk, embed, store, extract, connect),
- a **streaming chat** that writes each answer word by word while its pipeline
  stages light up, then shows the exact sources behind it.

So the full loop — add documents → ask → get a grounded, cited answer, while
watching the system's health — is driven entirely from the served UI. Nothing
here is Docker-specific: the same API runs bare under `uvicorn`, and the UI runs
under `vite dev` (which proxies to `localhost:8000`).
