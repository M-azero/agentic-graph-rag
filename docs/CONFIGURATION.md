# Configuration

Configuration is layered. Each layer overrides the one before it:

```
configs/default.yaml   <   configs/<profile>.yaml   <   environment (.env)
```

- **`default.yaml`** — every setting, with sensible defaults.
- **`<profile>.yaml`** — `local.yaml` (Ollama + open models, no keys) or
  `api.yaml` (cloud models). Pick with `GRAPHRAG_PROFILE`.
- **environment** — secrets (API keys) and service URLs only. Never put keys in
  YAML.

Change the profile with `make setup PROFILE=local` (or `api`), or set
`GRAPHRAG_PROFILE` directly.

The agent's **job presets** are the one piece of behaviour that is not
configured here: they are Markdown, one file per preset, in
[`prompts/`](../prompts/README.md). Both directories are resolved the same way —
found automatically in a source checkout, and pinned in the image by
`GRAPHRAG_CONFIG_DIR` / `GRAPHRAG_PROMPT_DIR`.

## The one-change LLM toggle

`GRAPHRAG_LLM="<provider>:<model>"` in `.env` flips the **reply LLM only**,
over whatever the profile chose:

```bash
GRAPHRAG_LLM=ollama:gemma4:e4b-it-q4_K_M   # local — no keys, no cloud
GRAPHRAG_LLM=gemini:gemini-3.5-flash       # API — needs GOOGLE_API_KEY
GRAPHRAG_LLM=anthropic:claude-opus-4-8     # API — needs ANTHROPIC_API_KEY
```

Then restart the API (`docker compose up -d api`, or restart uvicorn). The
value splits on the *first* colon, so Ollama tags with colons work.

Why this and not switching profiles: the profile also swaps the **embedding**
provider, and vectors ingested under one embedder are unreadable under another
(different spaces, often different dimensions) — a profile switch means
re-ingesting everything. `GRAPHRAG_LLM` touches nothing but chat, so you can
bounce between a local model and an API model against the same corpus.
Embeddings, OCR and rerank stay on the profile; the profile's `llm.extra`
kwargs are dropped when the pair changes (they're model-specific).

## Embeddings — the knobs

The embedding block exposes fine-grained control:

| Key              | What it does |
|------------------|--------------|
| `provider`       | `ollama` (local, reuses a pulled model) / `sentence_transformers` (local, in-process) / `openai` / `gemini` / `voyage` / `cohere` |
| `model`          | The embedding model name |
| `tokenizer`      | HF tokenizer for chunk sizing; defaults to `model`. Set it when `model` isn't an HF repo id (Ollama tags like `bge-m3:latest` aren't) |
| `dimensions`     | Truncate output dim (Matryoshka models like bge-m3 support this) |
| `device`         | `auto` / `cpu` / `cuda` / `mps` |
| `batch_size`     | Encoding batch size |
| `normalize`      | L2-normalize vectors (recommended for cosine) |
| `max_seq_length` | Max tokens per chunk the embedder will read |
| `query_prefix`   | Prepended to queries (e.g. `"query: "` for e5 models) |
| `document_prefix`| Prepended to documents |
| `cache.enabled`  | Cache vectors in Redis, keyed by `(model, text)` |

Under `provider: ollama` the server owns `max_seq_length` and `device` — setting
them logs a warning and changes nothing. Every other key still applies.

## Chunking

`chunking.strategy` chooses how documents are split:

- **`recursive`** (default) — split on structure (paragraphs → lines →
  sentences) using a token-aware length function, then hard-cap any oversized
  piece with token windowing. Good boundaries, guaranteed to fit.
- **`token`** — pure `encode → slide a window → decode` over the embedder's
  tokenizer. Deterministic and cheap, but can cut mid-sentence.
- **`semantic`** — embed sentences and start a new chunk where meaning shifts
  (opt-in quality mode; costs embeddings at ingest time).

`max_tokens` and `overlap` are measured in the *embedder's* tokens.

## OCR

`ocr.engine`:

- **`vision_llm`** (default) — a small vision model transcribes images.
  `provider: ollama` + a vision model runs locally; switch to `provider: gemini`
  + `model: gemini-2.5-flash` for the cloud.
- **`tesseract`** — offline, no model download, best for clean printed text.

**Verify your vision model actually reads images.** `ollama show` listing
`vision` is a claim, not a guarantee: `gemma4:e4b-it-q4_K_M` advertises it and
then answers "please provide the image", which OCR cannot distinguish from a page
that legitimately has no text. `gemma3:4b` reads the same page correctly. Test
with one page before trusting a model here.

**`ocr.min_text_chars`** (default `100`) decides when a page is a scan. Scanned
pages usually carry a thin text layer — a page number, a scanner header — so
"extracted some text" is not "read the page". Pages with a shorter text layer go
to OCR; OCR only replaces the text if it reads *more*, so a failed render can't
destroy what the text layer had. `0` restores empty-only behaviour, which
silently misses any scan bearing a page label.

**`ocr.max_concurrency`** (default `4`) is how many scanned pages of one PDF are
OCR'd at once. A vision-model call mostly waits on the network, so pages read
one by one made a long scan cost one full round trip per page. Pages are still
rendered one at a time (PDFium is not thread-safe) and at most this many page
images are held in memory. The `tesseract` engine is CPU-bound, so keep this
near the core count when tesseract is what runs.

## Graph extraction (`ingestion`)

`extract_graph: false` skips entity/relation extraction entirely — vector-only
RAG, and by far the biggest ingest speedup available.

`ingestion.llm` is an optional model just for extraction; unset, it uses the
top-level `llm`. Worth splitting out: extraction sees one chunk at a time, so it
needs far less context than chat, and on a small GPU context size decides whether
a model fits in VRAM at all. Model choice matters here beyond speed — extraction
must resist naming things that only mean something inside the document (state
labels, variables, grammar symbols). Small models often can't, and fill the graph
with entities like `Q0`..`Q16`. If graph expansion looks noisy, that's the knob.

`ingestion.max_concurrency` is how many extraction LLM calls run in parallel per
document (extraction is the slow part of ingest), and how many community
summaries are written at once. The graph writes stay serial, and are batched:
a document's entities, relations and `MENTIONS` edges go to Neo4j as one write
each (in slices of 1,000 rows), not three round trips per chunk.

Two post-ingest passes run automatically and can be tuned or disabled:

- **`ingestion.resolve_entities`** merges entities that name the same thing —
  "Acme" and "Acme Robotics" — which the per-chunk extractor can't see. It uses
  token containment plus name-embedding similarity (`similarity`, default 0.93),
  deliberately conservative because a wrong merge is worse than a missed one.
- **`ingestion.communities`** clusters the entity graph and LLM-summarizes each
  cluster (`max_communities`, `min_size`). Those summaries back the agent's
  `global_search` tool, which answers whole-corpus questions ("what are the main
  themes?") that no single chunk can. Both rebuild at the end of each ingest.
  A summary is stored with a hash of the prompt that wrote it, and a cluster
  whose prompt comes out unchanged keeps its summary instead of being
  re-summarized — so an upload pays only for the clusters it actually changed.

## Storage & retrieval

`storage.graph` / `storage.vector` select the backend. `storage.vector.provider`
is `neo4j` (vectors on `:Chunk` nodes, native ANN index) or `local` (exact numpy
search over files under `local_dir` — no service, fine to ~100k chunks per
corpus; chunk nodes still live in Neo4j for fulltext + graph edges).
`retrieval.top_k` is how many chunks reach the LLM; `candidate_k` is how many are
fetched before reranking; `graph_hops` bounds graph traversal *and* how far
graph-augmented retrieval follows relationships out from matched entities;
`rerank` picks the reranker (`ollama` / any chat model, `cross_encoder` local, or
`cohere` / `voyage`). See [`PROVIDERS.md`](PROVIDERS.md) for the trade-offs.

## Conversation and scope (`router`, `safety.ungrounded`)

The assistant should talk normally without becoming an open chatbot. Three
settings decide how it does that:

| Setting | Default | What it does |
| --- | --- | --- |
| `router.enabled` | `true` | Classifies each message before retrieval. Small talk gets a short reply. A request the router calls unrelated gets a polite decline if the relevance probe finds nothing either; if the documents match it, it is answered. Everything else goes on to the gate and the agent. Off: every message is a document question. |
| `router.llm` | `null` | The routing model. `null` uses the main `llm` and its fallbacks, at temperature 0. It always runs on the deployment's keys, never a user's own. |
| `router.history_turns` | `6` | How many recent turns the router reads, so a follow-up is understood. |
| `router.max_tokens` · `router.timeout_s` | `400` · `10` | The reply budget, and when to give up and treat the message as a document question. |
| `retrieval.min_relevance` | `0.5` in production | The relevance gate for document questions: a question whose best passage scores below this is refused as not covered. |
| `safety.ungrounded` | `repair` | What a groundedness block alone does: `repair` corrects the unsupported statements and screens the answer again, `flag` keeps it marked, `block` withholds it. Harmful content and a leaked prompt are always withheld. |
| `safety.judge_doc_chars` · `judge_total_chars` | `2000` · `8000` | The guard judge's reading limits. They must equal `judge.max_context_doc_chars` and `max_total_doc_chars` in the guard's policy. |

The router adds one short model call to each message. On a first message it runs
alongside the guard and the gate's probe, so it adds no waiting. On a follow-up,
the probe waits for the router's standalone rewrite.

## Exam papers (`exams`)

`/mock`, `/test` and `/solve` write new exam questions with marking schemes, and
`/mark` marks the answers. They run outside the agent, with calls of their own
(see [`ARCHITECTURE.md`](ARCHITECTURE.md#exam-papers)).

| Setting | Default | What it does |
| --- | --- | --- |
| `exams.llm` | `null` | The model that writes, checks and marks. `null` uses the main `llm` and its fallbacks. Someone who picks a model in the chat, or brings their own key, gets that one. |
| `exams.write_temperature` · `check_temperature` | `0.6` · `0.1` | Writing wants variety, or every paper on a topic is the same paper. Checking and marking want none. |
| `exams.check_extra` | `{}` | Extra arguments for the model that checks, over its own `extra`. Production sets `{ reasoning_effort: low }`: a model that thinks first solves the question right more often. |
| `exams.max_tokens` | `8000` | The reply budget of one call. Every model in the fallback chain has to accept it. |
| `exams.at_once` | `4` | Model calls one paper makes at the same time. |
| `exams.timeout_s` | `150` | When to give up on one call. |
| `exams.check` | `true` | Solve every question a second time before it is shown. Off costs less than half, and the paper then says its solutions were not checked. |
| `exams.question_tokens` | `25000` | What a question with working may cost on average, and a ticked one a quarter of it. Once a paper has used that much, nothing is rewritten any more, what is left is checked without thinking first, and the paper says which solution the check did not finish. `0` is no limit. |

A question with working costs 10,000 to 25,000 tokens, about two ordinary
answers, and a ticked one about 5,000. A paper of five written questions takes
one to three minutes. The tokens count against the reader's limits like any other
answer, so the default of 300,000 a day is about two such papers; the whole
paper counts as one message.

## Authentication (`auth`)

Off by default (dev). Turn on with `auth.enabled: true`:

- Requests must send `Authorization: Bearer <key>` (or `X-API-Key: <key>`).
- The **verified key determines the user** — the `X-User-Id` header is ignored,
  so tenant identity can't be spoofed.
- Keys are stored only as SHA-256 hashes (in Redis). They're shown **once** at
  creation.
- Mint keys with `graphrag apikey <user>` or (admin) `POST /users`; revoke every
  key a user holds with `graphrag revoke <user>` or `DELETE /users/{id}/keys`.
- User management is admin-gated and **fails closed**: with auth on you must set
  `GRAPHRAG_ADMIN_KEY` in `.env` and send it as `X-Admin-Key`. Without the key
  configured, `POST /users` / `GET /users` are locked — otherwise anyone could
  create a user and mint themselves a valid key.

**Accounts and sessions:**

| Key                    | Default | What it does |
|------------------------|---------|--------------|
| `open_registration`    | `true`  | `false` → only an admin can create accounts (use the console's **Invite**) |
| `session_ttl_days`     | `30`    | Cookie lifetime and the session row's expiry |
| `otp_ttl_minutes`      | `15`    | How long an emailed code stays valid |
| `otp_max_attempts`     | `5`     | Guesses per code, for verification *and* password reset |
| `cookie_secure`        | `auto`  | `auto` derives it per request from `X-Forwarded-Proto`. Pin to `"true"` (quoted) once every request arrives over TLS — a Secure cookie is silently discarded over plain HTTP |

**Lockout after failed logins:**

| Key                     | Default | What it does |
|-------------------------|---------|--------------|
| `lockout_threshold`     | `10`    | Consecutive failures before the account locks. `0` disables lockout |
| `lockout_base_seconds`  | `60`    | The first lock past the threshold; each further failure doubles it |
| `lockout_max_seconds`   | `3600`  | Ceiling on that backoff |

Deliberately loose: someone working through a password manager should not lock
themselves out, and `rate_limits` below is what caps attack volume. The lock is
what stops a slow, distributed guess that stays under every rate limit. State
lives in Postgres rather than Redis — the Redis counters used for quotas fail
*open* by design, which is right for a quota and exactly wrong for a lockout.
Clear one with `make unlock EMAIL=…` or the console's **Unlock** action.

**Per-IP limits on unauthenticated endpoints (`auth.rate_limits`):**

| Key      | Default      | Endpoint |
|----------|--------------|----------|
| `login`  | `10/minute`  | `POST /auth/login` |
| `signup` | `5/minute`   | `POST /auth/signup` |
| `verify` | `10/minute`  | `POST /auth/verify` |
| `resend` | `3/minute`   | `POST /auth/resend` — tightest, because it sends email |
| `reset`  | `5/minute`   | `POST /auth/forgot-password` and `/auth/reset-password` |

These apply *in addition to* `api.rate_limit`, not instead of it. An empty
string disables one. They key on `X-Real-IP`, which the bundled Caddy sets —
`X-Forwarded-For` is appended to, so its first entry is attacker-controlled and
is never trusted. `tests/unit/test_api_exposure.py` fails if a new
unauthenticated `/auth/*` endpoint ships without one.

## Limits & resources

**API limits (`api` block):**

| Key                   | What it does |
|-----------------------|--------------|
| `rate_limit`          | Requests per window, per user (falls back to IP), e.g. `"60/minute"` |
| `max_upload_mb`       | Reject uploads larger than this. **Also raise `MAX_UPLOAD_MB` in `.env`** — Caddy rejects bigger bodies before the API sees them |
| `max_files_per_user`  | Files you may currently store (default **10**). `DELETE /ingest/files/{id}` frees a slot |
| `cors_origins` / `cors_methods` / `cors_headers` | Restrict cross-origin access |

**Container RAM/CPU (`.env`):** `API_MEM_LIMIT`, `API_CPU_LIMIT`,
`WORKER_MEM_LIMIT`, `WORKER_CPU_LIMIT`, `NEO4J_MEM_LIMIT`, `NEO4J_HEAP`,
`NEO4J_PAGECACHE`, `REDIS_MAXMEMORY`, `OLLAMA_MEM_LIMIT`, … plus
`OMP_NUM_THREADS` (CPU threads for local model math) and
`GRAPHRAG_WORKER_CONCURRENCY` (parallel ingest jobs). Tune to your machine.

## Multi-user (`tenancy`)

Each user gets an isolated knowledge base. The heavy models (embedder, reranker,
LLM) are loaded **once and shared** across all users — only lightweight
store/retriever wrappers are per-user, so memory stays flat as users grow.

| Key                    | What it does |
|------------------------|--------------|
| `enabled`              | Turn multi-user routing on/off |
| `default_user`         | Namespace used when no user is given |
| `per_tenant_database`  | `false`: isolate by a `corpus` tag inside one Neo4j DB (works on Community). `true`: a real Neo4j database per user (**requires Enterprise**) |
| `database_prefix`      | Prefix for per-user database names (Enterprise mode) |
| `max_active_tenants`   | Upper bound on the in-memory tenant cache; evicting a tenant drops only cheap wrappers, never the shared models. **Counts shelves, not people** — a user with four shelves holds four entries |

**Choosing a user per request:**

- **API:** send an `X-User-Id: alice` header. Missing → `default_user`.
- **UI:** the user picker (top-right) selects/creates a user and stores it locally.
- **CLI:** `graphrag ingest data/x.pdf --user alice`, `graphrag query "..." --user alice`.

Conversation memory is namespaced per corpus, so threads never cross accounts —
or shelves.

## Shelves & job presets

A **shelf** subdivides one account's knowledge base by subject. Its corpus is
`{tenant}.{slug}`, or the bare tenant id for the default shelf, so each shelf has
its own entities, community summaries and vector storage. Nothing here is
configurable per deployment — shelves are created by users through `/shelves` —
but two things are worth knowing:

- The cap is `shelves.MAX_SHELVES` (24). Each shelf is a real resource: its own
  graph constraints and, under the DuckDB provider, its own file and open handle.
- A shelf's **slug is permanent**. Renaming changes the display name only;
  changing the slug would strand everything stored under the old corpus.

A **preset** is the job the assistant is doing with a shelf — one of `general`,
`study`, `exam`, `research`, `finance`, `legal`, `medical`, `code`, `business`,
`writing`, `teaching`, `summary`. Each shelf stores the one it opens with; a
request may override it per question.

The prompts themselves are Markdown in [`prompts/`](../prompts/README.md), one
file per preset, read once at startup and cached — **restart to pick up an
edit**. `prompts/README.md` states the contract a preset has to satisfy; the
short version is that a preset narrows what counts as a good answer and may
never relax the grounding, citation or refusal rules above it in the prompt.

| Key                    | What it does |
|------------------------|--------------|
| `GRAPHRAG_PROMPT_DIR`  | Where to read `prompts/*.md` from. Set in the image to `/app/prompts`; a source checkout finds the directory on its own. Point it at your own copy to override the shipped prompts without forking |

| Key                    | What it does |
|------------------------|--------------|
| `agent.default_preset` | Preset for a shelf that names none, and for a request that sends none. Defaults to `general`, which defers to `agent.default_style` — that is what keeps pre-preset API clients rendering exactly the prompt they always did |
| `agent.default_style`  | Phrasing used *only* under the `general` preset. A job preset replaces it, since both control the same axis |
| `agent.max_tool_iterations` | Tool rounds one answer may make (default `6`). The last model call is told it is the last; a model that still asks for a search gets one more call, without tools, that writes the answer from the passages already found. The reader never sees a step-limit error |

## Pipeline inspector (`trace`)

Powers the `/pipeline` page — the live diagram of a real run (see
[`ARCHITECTURE.md`](ARCHITECTURE.md#observing-a-run--the-pipeline-inspector)).
On by default, because it is inert until a run asks for it: nothing binds a
tracer on the ordinary query path, so an untraced request pays a single
context-variable read.

| Key                       | Default | What it does |
|---------------------------|---------|--------------|
| `trace.enabled`           | `true`  | Off returns 404 for the whole `/trace/*` surface and binds no tracer. Turn it off to hide the inspector entirely |
| `trace.include_text`      | `true`  | With it off, long strings in a trace (chunk text, the question, the answer) are replaced by their length — the shape of a run stays visible without the document text itself |
| `trace.max_steps`         | `200`   | A run that produces more steps is truncated, with one marker appended — bounds a looping agent's trace |
| `trace.max_preview_chars` | `1200`  | Per-string cap on any input/output value stored in a step |
| `trace.ttl_seconds`       | `3600`  | How long a finished trace is kept in Redis |

Every trace is scoped to the tenant that produced it and carries their question
and excerpts of their documents, so `/trace/*` requires a caller and a foreign
trace 404s. A traced run enforces the same message limits and records the same
tokens as `/query` — it is a real request, billed normally.

## Outside tools for the agent (`mcp_client`)

Remote MCP servers whose tools the agent may call, such as a web search. Inert
until `servers` lists one. Then on for every shelf unless its owner turns it
off, and the agent decides per question whether to use them. See [`MCP.md`](MCP.md#outside-tools-for-the-agent) for what
changes on a shelf that does, and how the calls are fenced.

| Key                                | Default | What it does |
|------------------------------------|---------|--------------|
| `mcp_client.enabled`               | `true`  | Off ignores `servers` entirely |
| `mcp_client.servers`               | `[]`    | The servers; keys below |
| `mcp_client.max_tools`             | `12`    | Across all servers. Every tool's schema is sent on every agent turn |
| `mcp_client.refresh_s`             | `3600`  | How often tool lists are fetched again (at least 60) |
| `servers[].name`                   | —       | Short identifier (`[a-z][a-z0-9_]`, up to 24). Tools become `ext_<name>_<tool>`; results are cited as `EXT:<name>` |
| `servers[].url`                    | —       | The server's streamable HTTP endpoint. `https` unless `allow_private` |
| `servers[].description`            | `""`    | Shown to users beside the shelf switch, and to the model |
| `servers[].headers`                | `{}`    | Sent on every request. Write secrets as `${VAR}`, read from the environment |
| `servers[].tools`                  | `[]`    | Allowlist of the server's tool names; empty exposes all |
| `servers[].allow_private`          | `false` | Allow private addresses and plain `http`, for a server on your own network |
| `servers[].timeout_s`              | `30`    | Per call, connection included |
| `servers[].max_output_chars`       | `6000`  | A longer result is cut there |

## Secrets (`.env`)

Only set the keys for providers you actually enable:

```
ANTHROPIC_API_KEY=...   # reply LLM (api profile)
GOOGLE_API_KEY=...      # Gemini OCR / embeddings
VOYAGE_API_KEY=...      # embeddings + rerank
OPENAI_API_KEY=...      # optional
COHERE_API_KEY=...      # optional
```
