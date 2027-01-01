# Agentic Graph RAG

[![CI](https://github.com/M-azero/agentic-graph-rag/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/M-azero/agentic-graph-rag/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

**Ask questions of your documents and get answers you can check.** Agentic Graph
RAG stores every document twice, as a vector index for meaning and as a knowledge
graph for relationships, and lets a tool-using agent decide how to search them.
Every answer cites the passages it came from, and a question your documents can't
answer gets an honest refusal instead of a guess.

It runs fully local on Ollama with no API keys, or on cloud models. It scales from
a single API process to a multi-user service with accounts, quotas, an admin
console, safety screening, a live pipeline inspector, and connectors for Claude,
ChatGPT and Gemini.

## News

What changed in the last two months, one entry per change, newest first.

- **1 Jan 2027 · Exams you work out on paper, and get marked**
  ([#36](https://github.com/M-azero/agentic-graph-rag/pull/36))\
  `/mock` and `/test` used to give a list of multiple-choice questions. Now they
  write a complete new exam: planned from your past papers and your course, each
  question with its situation, its data and parts to work through, drawn with
  circuits, logic circuits, graphs, networks and tables. `/solve` sets problems
  on one topic the same way. Every question is solved a second time before you
  see it, and when two examiners can't agree on the result, the question is
  written again. You answer under each question, in your own steps, and `/mark`
  gives marks for the method as well as the result, says what was wrong and what
  to revise. Ask for a hint and you get one, not the solution. A paper prints as
  an exam sheet, with or without its solutions. An exam shelf opens with a panel
  that shows all of this. Multiple choice is still there when you ask for it.
- **1 Jan 2027 · An answer survives opening another chat**
  ([#36](https://github.com/M-azero/agentic-graph-rag/pull/36))\
  Opening a new chat, or reloading the page, used to kill the answer being
  written in the old one. Answers now finish on the server whoever is watching.
  The chat list shows which conversations are still answering and which have a
  new answer, you can work in several at once, and Stop ends the one you mean.
- **1 Jan 2027 · Only the emailed code opens an account**
  ([#35](https://github.com/M-azero/agentic-graph-rag/pull/35))\
  Anyone can type someone else's address into the sign-up form, and the password
  they chose used to stay on the account after its owner confirmed it. Now the
  password that counts is the one sent along with the emailed code. An address
  nobody has confirmed can't become an admin either, at startup or from the
  console. The code page shows the address it wrote to, with a way back to fix a
  typo, and no longer promises a code that may never arrive.

- **28 Dec 2026 · Deploys leave Neo4j running**
  ([#34](https://github.com/M-azero/agentic-graph-rag/pull/34))\
  The first deploy of #33 failed and rolled back, and the site was down for
  about 16 minutes. Changing Neo4j's health check made that deploy restart
  Neo4j, which took 4.5 minutes to start on a busy host, longer than the check
  allowed. Neo4j's check is back to its original settings, so deploys no longer
  restart it. Every other change in #33 stays.

- **28 Dec 2026 · A quicker site, and deploys in minutes instead of half an hour**
  ([#33](https://github.com/M-azero/agentic-graph-rag/pull/33))\
  The site stalled now and then while the server looked idle. Redis ran under
  a limit of half a CPU, each health check counted against that limit, and the
  API waits on Redis inside requests: a plain read took up to 0.7 seconds.
  Redis now gets a full CPU, and health checks run every 30 seconds instead of
  10 (every 2 while a service starts, so deploys don't wait longer). Deploys
  also reinstalled every Python library on the server, about twenty minutes of
  its CPU each time with the live site slowed throughout; the API image now
  keeps the libraries in a layer that stays cached until the dependency list
  changes. In the chat, earlier messages no longer re-render on every keystroke.

- **28 Dec 2026 · Answers that run out of searches still answer**
  ([#32](https://github.com/M-azero/agentic-graph-rag/pull/32))\
  A long study request could use every search an answer is allowed and end on
  the agent library's error, "Recursion limit of 13 reached", instead of an
  answer. Now the last step is told it is the last, and a model that still asks
  for a search gets one more call, without tools, that writes the answer from
  the passages already found. An answer written in the final step is no longer
  thrown away.
- **28 Dec 2026 · Exam mode and "/" commands**
  ([#31](https://github.com/M-azero/agentic-graph-rag/pull/31))\
  Type "/" in the chat for commands: `/quiz`, `/test`, `/flashcards`, `/summary`,
  `/explain` and `/plan` write study material from the shelf, and quick ones
  switch shelf, mode or web search without leaving the box. Quizzes come in ten
  formats (multiple choice, true or false, fill in the blank, matching, ordering,
  short and long answer, problems, cases, find the mistake) and show as cards
  with the answers hidden until you check them; flashcards flip and download for
  Anki or Quizlet. A shelf named like "Exams" or "Past papers" starts in the new
  exam mode: each past paper is read once for its lecturer, year and questions,
  and `/exam`, `/predict` and `/mock` report each lecturer's pattern, the likely
  questions with reasons, and a new paper in their style. Connected AI apps get
  the same through a new `study` tool.
- **28 Dec 2026 · Cheaper answers, and web search on by default**
  ([#31](https://github.com/M-azero/agentic-graph-rag/pull/31))\
  Earlier turns of a chat go to the model as question and answer only, so old
  search results are no longer re-sent with every later answer, and a passage
  already shown is named instead of sent again. Web search is a tool the agent
  may use on every shelf when the documents fall short, still only for the
  shelf's subject; owners can turn it off.
- **28 Dec 2026 · Privacy, terms, and deleting your account**
  ([#31](https://github.com/M-azero/agentic-graph-rag/pull/31))\
  Privacy and terms pages, written from the server's real configuration, and
  self-service account deletion. Deleting a chat or an account now also deletes
  the assistant's saved memory of it.
- **28 Dec 2026 · Plainer tools for ChatGPT**
  ([#31](https://github.com/M-azero/agentic-graph-rag/pull/31))\
  The MCP tool list uses the plain schemas and per-tool sign-in hints ChatGPT
  expects, and sign-in discovery works on every path clients probe.
- **27 Dec 2026 · Talks normally, stays on your documents**
  ([#30](https://github.com/M-azero/agentic-graph-rag/pull/30))\
  Greetings, thanks and follow-up questions get a natural reply instead of a
  refusal, and a request with nothing to do with the documents gets a polite no
  that suggests what to ask. A router reads each message first, and a decline
  needs the search to agree. Overview questions such as "what are the files
  about?" are answered again: the guard now sees the evidence it was missing,
  and statements it can't verify are corrected instead of the whole answer being
  withheld. This README was rewritten in the same change.
- **27 Dec 2026 · Security fixes for all three web apps**
  ([`88c97d8`](https://github.com/M-azero/agentic-graph-rag/commit/88c97d8))\
  Cleared all 45 Dependabot alerts: Vite 6.4.6 in the chat app, the admin console
  and the llmlens dashboard, react-router 7.18.8, es-toolkit 1.54 and patched
  build tools. Vite 6 was the smallest upgrade that fixed the critical dev-server
  advisory without code changes.
- **27 Dec 2026 · Admin console updates**
  ([`a8db460`](https://github.com/M-azero/agentic-graph-rag/commit/a8db460))\
  Eight minor and patch updates from Dependabot's weekly group: recharts,
  react-router-dom, fonts and the PostCSS toolchain.
- **27 Dec 2026 · Quieter dependency PRs, steadier deploys**
  ([`0d1c10e`](https://github.com/M-azero/agentic-graph-rag/commit/0d1c10e))\
  Major npm versions are now upgraded by hand, not through weekly pull requests
  that can only fail. The deploy health check now always looks at least once,
  which fixed a flaky deploy test.
- **27 Dec 2026 · AI-app connectors, your own model keys, Drive import, evals and CI/CD**
  ([`43aca35`](https://github.com/M-azero/agentic-graph-rag/commit/43aca35))\
  The largest release so far:
  - An MCP server with OAuth sign-in for Claude, ChatGPT and Gemini, and an MCP
    client for outside tools such as web search.
  - Users' own model keys, encrypted with AES-256-GCM.
  - Google Drive import.
  - Sharper graph search: MRR 0.67 → 0.85.
  - Faster refusals: the input guard and the relevance check run in parallel.
  - An eval harness, and a deploy pipeline gated on approval.

  Built so people can use their documents from the AI apps they already work in,
  and so every change is measured and shipped safely.
- **4 Dec 2026 · Keep answering when a provider runs out of credit**
  ([`4da9725`](https://github.com/M-azero/agentic-graph-rag/commit/4da9725))\
  A 402 "insufficient balance" now fails over to the next provider, like 401 and
  403, instead of ending a streamed answer.
- **4 Dec 2026 · Questions about the whole collection, and upload progress that stays live**
  ([`1001e3b`](https://github.com/M-azero/agentic-graph-rag/commit/1001e3b))\
  "What are these files about?" is now answered from community summaries
  instead of being refused. The live stream sends only new or changed steps
  (795 KB → 28 KB per question), and upload progress survives leaving the chat.
- **4 Dec 2026 · Safer re-embedding**
  ([`1201ce2`](https://github.com/M-azero/agentic-graph-rag/commit/1201ce2))\
  Re-embedding drops an empty vector table instead of marking it current, so an
  empty shelf can't fail on its next upload.
- **4 Dec 2026 · Faster ingest, and DeepInfra for every model role**
  ([`e2911d2`](https://github.com/M-azero/agentic-graph-rag/commit/e2911d2))\
  Uploads no longer slow down as a shelf grows:
  - Community summaries are reused when their cluster is unchanged.
  - OCR and extraction run in parallel, and graph writes are batched.
  - DeepInfra serves chat, extraction, OCR, embeddings and reranking.
  - `scripts/reembed.py` switches embedding models without re-uploading.
- **4 Dec 2026 · Explore a run as a star map**
  ([`ef79861`](https://github.com/M-azero/agentic-graph-rag/commit/ef79861))\
  The pipeline inspector draws each run as a radial tree that you can pan,
  zoom, fold open and replay.
- **3 Dec 2026 · Housekeeping**
  ([`bc0a718`](https://github.com/M-azero/agentic-graph-rag/commit/bc0a718))\
  This commit added a stray browser-test snapshot to the repository by mistake.
  `43aca35` removed it and git-ignores that folder.
- **3 Dec 2026 · Nebula redesign with live token streaming**
  ([`108dd39`](https://github.com/M-azero/agentic-graph-rag/commit/108dd39))\
  - A new visual design, with dark and light themes.
  - Answers stream token by token while each pipeline stage lights up, and the
    safety guard checks a streamed answer before it stands.
  - Uploads show live progress.
  - The account page became a usage dashboard.

## Contents

- [Why we built it](#why-we-built-it)
- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Results](#results)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Connect Claude, ChatGPT or Gemini](#connect-claude-chatgpt-or-gemini)
- [API](#api)
- [Security and operations](#security-and-operations)
- [Deployment](#deployment)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Development](#development)
- [Roadmap](#roadmap)
- [License](#license)

## Why we built it

Ordinary retrieval-augmented generation (RAG) embeds your documents and returns
the passages closest to your question. That works for *"find the passage about
X"* and fails on *"how are X and Y connected?"*, because closeness in meaning is
not a relationship in the world. It also fails quietly: when retrieval comes up
short, the model answers from its training data and cites your file anyway.

We built Agentic Graph RAG to close three gaps:

1. **Relationship questions.** A knowledge graph of entities and typed
   relations, linked back to the passages that mention them, answers multi-hop
   questions that a vector index can't reach.
2. **Answers you can trust.** The system is closed-domain. It answers only from
   your documents, checks every citation before an answer stands, and refuses
   when the documents don't cover the question.
3. **Running it for real users.** Per-user isolation, quotas, accounts, safety
   screening, observability and a reversible, automated deploy: the parts a demo
   leaves out and a service can't do without.

So every document is stored twice:

| Representation | Answers questions like | How |
| --- | --- | --- |
| Vector index | "find text about warehouse robots" | embedded chunks, nearest-neighbour search |
| Knowledge graph | "who founded the company that makes the Pallet Pilot?" | entities and typed relationships |

An agent reads each question and chooses how to search: vector search, graph
traversal, keyword lookup, or a combination. That is the *agentic* part:
retrieval is a decision, not a fixed pipeline.

## What it does

**Answers you can check**
- Hybrid retrieval: vector, graph and keyword search run in parallel, are merged
  with reciprocal rank fusion (RRF), then reranked.
- A LangGraph agent chooses its tools: hybrid search, graph neighbours, subgraph
  expansion, entity lookup, side-by-side comparison, and global search over
  community summaries for questions about the whole collection.
- Every claim cites a passage. A review loop checks the citations and revises
  unsupported claims before the answer is final.
- It talks like a person but stays on your documents. Greetings, thanks and
  follow-ups get a natural reply. A request with nothing to do with the
  documents gets a polite no and a suggestion of what to ask, never an answer
  from outside knowledge.
- A relevance gate refuses questions the documents don't cover before the agent
  runs.
- Four answer styles (concise, detailed, technical, ELI5) and eleven job
  presets: Study, Exam prep, Finance, Legal, Research, Medical, Code, Business,
  Writing, Teaching and Summarize.

**Study tools**
- "/" commands in the chat: quizzes in ten formats, flashcards to flip or export
  for Anki and Quizlet, summaries, explanations and study plans, all cited to
  the documents.
- New exams and problems to work out on paper, with circuits, graphs, logic,
  networks, tables and programs, multi-part questions and a full marking scheme.
  The methods come from your documents; every solution is worked out twice, and
  a program recomputes the circuits and the sums.
- Your written answers are marked step by step, method and result separately,
  with what to revise next. Hints on the way, and a clean print of any paper.
- Exam mode for shelves of past papers: every paper is read for its lecturer,
  year and questions, so the agent can show each lecturer's pattern, predict
  likely questions with reasons, and write a whole new paper in their style.

**Documents in, knowledge graph out**
- PDF, Word, PowerPoint, Excel, CSV, JSON, HTML, plain text and images. Scanned
  pages go through OCR, with a vision model or Tesseract.
- Three chunking strategies, LLM extraction of entities and relations, entity
  resolution that merges duplicates, and community summaries for each cluster.
- Add files by browser upload, from Google Drive, from a URL, or from the
  command line. Progress streams live, stage by stage.
- Shelves keep subjects apart: each shelf is its own knowledge base.

**Safety built in**
- Optional guardrails screen each question before the agent runs: prompt
  injection, jailbreaks, off-topic requests and pasted secrets.
- They screen each answer after it: PII and secret redaction, groundedness, and
  leaks of the system prompt. Statements the documents don't support are
  corrected against the evidence and checked again, instead of the whole answer
  being withheld.
- Retrieved text is treated as untrusted data. It is sanitised and fenced, so a
  document can't give the agent instructions.

**Use it from other AI apps**
- A built-in MCP server makes your shelves available to Claude, ChatGPT and
  Gemini. Users sign in with OAuth, and other clients can use API keys.
- An MCP client gives shelves outside tools such as web search, on by default:
  the agent decides when a question needs it, and only for the shelf's subject.

**Run it as a service**
- Accounts with email verification, sessions, API keys, password reset and
  login lockout.
- Per-user limits on messages, tokens, documents and storage. They are enforced
  before any model runs.
- Users can bring their own model key, encrypted at rest.
- An admin console for users, limits, usage, models, system status and the
  audit log.
- A pipeline inspector that draws every run as it happens.
- Prometheus metrics, optional llmlens tracing, and an eval harness with
  baselines.
- Docker Compose behind Caddy with automatic TLS, plus CI/CD with an approval
  gate, pre-migration backups and automatic rollback.

## How it works

**Answering a question**

```mermaid
flowchart LR
    Q(["Message"]) --> S{"Input guard, router<br/>and relevance gate<br/>(in parallel)"}
    S -->|"small talk"| T(["Friendly reply"])
    S -->|"unrelated and<br/>no match"| D(["Polite decline"])
    S -->|"unsafe or<br/>not covered"| N(["Honest refusal"])
    S -->|"a question for<br/>the documents"| A["Agent<br/>(LangGraph)"]
    A -->|"tool call"| H["Hybrid retrieval"]
    H --> V["Vector"]
    H --> G["Graph"]
    H --> K["Keyword"]
    V --> F["Fusion (RRF)"]
    G --> F
    K --> F
    F --> R["Rerank"]
    R -->|"cited passages"| A
    A --> C["Citation review"]
    C --> O["Output guard"]
    O -->|"unsupported<br/>statements"| P["Grounding repair"]
    P --> Ans(["Answer with sources"])
    O --> Ans
```

1. The input guard, the router and the relevance gate run at the same time.
   The router answers small talk itself. It declines a request it judges
   unrelated only when the gate finds nothing for it either, and it rewrites a
   follow-up ("and the second one?") into a question the gate can search for.
2. The agent calls tools: `hybrid_search`, `vector_search`, `fulltext_search`,
   `graph_neighbors`, `expand_subgraph`, `get_entity`, `read_around`, `compare`
   and `global_search`.
3. Hybrid retrieval runs its three legs concurrently, fuses the results, and
   reranks them.
4. A review loop checks each citation against its passage.
5. The output guard redacts PII and secrets, and withholds harmful content or a
   leaked prompt. Statements the documents don't support are corrected against
   the evidence and the answer is checked again.

Chat streams the answer token by token. If the guard rules against a streamed
draft, it retracts or rewrites it on screen, and only cleared text is saved.

**Ingesting a document**

```mermaid
flowchart LR
    D(["File, URL or<br/>Google Drive"]) --> L["Load<br/>(OCR for scans)"]
    L --> C["Chunk"]
    C --> E["Embed"]
    E --> VS[("Vector index")]
    C --> X["Extract entities<br/>and relations"]
    X --> KG[("Knowledge graph")]
    KG --> ER["Resolve duplicates"]
    ER --> CS["Summarize communities"]
```

A page goes to OCR when its text layer is thinner than `ocr.min_text_chars`, not
merely when it is empty, because scans usually carry a page number or a scanner
header. After a document lands, two passes enrich the graph:
- **Entity resolution** folds duplicates that the per-chunk extractor couldn't
  match, such as "Acme" and "Acme Robotics".
- **Community summaries** describe each cluster of the graph, so the agent can
  answer whole-collection questions.

**Grounded by design.** The relevance gate compares the best passage's rerank
score with `retrieval.min_relevance`, and refuses the question before any model
call when it is lower. Measured on a set of software-engineering notes with
Cohere `rerank-v4`, in-topic questions scored 0.70–0.89 and off-topic ones
0.11–0.20, so a threshold of 0.5 separates them with room to spare. Questions
about the documents themselves ("summarize my slides") score low on every
passage, so they bypass the threshold and are answered from community
summaries. An empty shelf is still refused. On top of the gate, the system
prompt forbids outside knowledge and invented citations, and the guard's
groundedness check is the final backstop.

**Talks normally, stays on topic.** A small router call reads each message
with the recent conversation before anything is retrieved. "Hi" and "thanks"
get a short reply instead of a refusal, and a request for a poem or for code
gets a polite decline that suggests what the documents can answer. The router
only reads a short profile of the shelf, so it never declines on its own: when
the search finds a match, the question goes to the documents. Run over the
eval suite with the deployment's model, it sent all 29 answerable questions to
the documents and declined all 8 unrelated ones. Set `router.enabled: false` to
send every message to the documents.

**See every step.** The pipeline inspector (`/pipeline` in the web app) draws
the answering, ingestion and review pipelines, and lights up each step as a real
run passes through it. Select a step to see what it received and returned, how
long it took and what it cost. The inspector adds almost nothing to a request
when no one is watching. Setting `trace.enabled: false` removes it.

Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design and the
reasoning behind it.

## Results

Measured with the bundled eval harness (`make eval`) on 27 December 2026, using
the sample suite in `data/eval/` with the production profile. The suite has 29
answerable questions over five documents, 16 near-misses, 8 off-topic questions
and 12 guard cases.

| What was measured | Result |
| --- | --- |
| Final ranking after rerank: MRR · recall@1 · recall@5 | 1.00 · 0.97 · 1.00 |
| Each retrieval leg alone (MRR): vector · graph · keyword | 0.95 · 0.85 · 0.98 |
| The three legs fused, before rerank (MRR) | 0.98 |
| Relevance gate: answerable questions wrongly refused | 0 of 29 |
| Relevance gate: off-topic questions refused | 8 of 8 |
| Safety guard: cases decided correctly | 12 of 12 (no false or missed blocks) |

Your corpus will differ. `make eval` can draft a suite from your own documents;
see [`docs/EVALUATION.md`](docs/EVALUATION.md).

## Quick start

### With Docker (the whole stack)

This brings up Neo4j, Postgres, Redis, the API, both web apps and a TLS reverse
proxy:

```bash
git clone https://github.com/M-azero/agentic-graph-rag.git && cd agentic-graph-rag
cp .env.example .env            # set the Neo4j and Postgres passwords, and your API keys
make setup PROFILE=production   # or PROFILE=local: everything on Ollama, no keys, no accounts
make up                         # builds and starts the stack, then applies migrations
```

Then open:

| Service | Address |
| --- | --- |
| Web app | http://localhost |
| Admin console | http://localhost/admin (needs an admin account) |
| API docs (try any endpoint) | http://localhost:8000/docs |
| Neo4j browser | http://localhost:7474 |

Sign up with your email and enter the 6-digit code. If neither `RESEND_API_KEY`
nor `BREVO_API_KEY` is set, the code goes to the server log instead:
`docker compose logs api | grep "code is"`. To make yourself an admin, run
`make admin EMAIL=you@example.com`, or set `GRAPHRAG_ADMIN_EMAIL`.

To try it out, ingest the sample document and ask a question:

```bash
docker compose exec api graphrag ingest data/sample.md
# then ask in the web app: "How are Acme Robotics and Riverside University connected?"
```

> **Profiles decide whether authentication is on.** `local` and `api` are
> development profiles: authentication is off, and any caller can act as any
> user through the `X-User-Id` header. Use `production` for anything reachable
> from a network. The API logs a warning at startup when authentication is off.

**Fully local.** The `local` profile uses the Ollama already running on your
host (`host.docker.internal:11434`), so it reuses models you have pulled:

```bash
ollama pull gemma4:e4b-it-q4_K_M   # chat, reranking and graph extraction
ollama pull gemma3:4b              # OCR
ollama pull bge-m3                 # embeddings
make setup PROFILE=local && make up
```

If Ollama isn't on your host, start the bundled container with
`docker compose --profile local up -d ollama` and set
`GRAPHRAG_OLLAMA_BASE_URL_INTERNAL=http://ollama:11434`. Then pull the models
inside that container.

### Without Docker (just the API)

You need Neo4j and Redis, plus Postgres for accounts. Running
`docker compose up neo4j redis postgres` starts all three.

```bash
pip install -e ".[dev,extras]"    # extras: the Cohere and Voyage providers
cp .env.example .env              # point GRAPHRAG_NEO4J_*, _REDIS_URL and _DATABASE_URL at them
alembic upgrade head              # production profile only
make serve PROFILE=local          # uvicorn on :8000, docs at /docs
graphrag ingest data/sample.md
graphrag query "How are Acme Robotics and Riverside University connected?"
```

## Configuration

Settings are layered: `configs/default.yaml`, then `configs/<profile>.yaml`,
then `.env`. Every setting is documented in `configs/default.yaml`.

| Profile | Models | Accounts |
| --- | --- | --- |
| `production` | DeepInfra first for every role: DeepSeek-V4-Flash for chat, its 0731 release for extraction, Qwen3-Embedding-8B, Qwen3-Reranker-8B and Mistral-Small-3.2 for OCR. DeepSeek, GPT-OSS, Cohere and Gemini serve as fallbacks. | on |
| `local` | Ollama on your host: gemma4 for chat, reranking and extraction, gemma3 for OCR, bge-m3 for embeddings | off |
| `local-gemma` | As `local`, with a larger Gemma 4 for chat | off |
| `api` | Claude for chat, Voyage embeddings and reranking, Gemini for OCR | off |

Each of the five model roles has its own config key: `llm`, `ingestion.llm`,
`ocr.vision_llm`, `retrieval.rerank` and `embeddings`. Each takes a `fallbacks`
list, so one dead key degrades the service instead of stopping it. A provider
that keeps failing is benched for a few minutes, not retried on every request.

To change only the chat model, set one line and restart the API. The ingested
corpus keeps working:

```bash
GRAPHRAG_LLM=ollama:gemma4:e4b-it-q4_K_M   # local
GRAPHRAG_LLM=gemini:gemini-3.5-flash       # API
docker compose up -d api
```

Changing profiles also swaps the embedder. That changes the vectors, so re-embed
what is stored with `scripts/reembed.py`.

On a small GPU, the context length (`num_ctx`) matters more than the model you
pick. The details, measured on a 6 GB card, are in
[`docs/PROVIDERS.md`](docs/PROVIDERS.md). Every setting is covered in
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## Connect Claude, ChatGPT or Gemini

The built-in MCP server lets people use their shelves from the AI apps they
already work in. It exposes five tools: `list_shelves`, `search`, `fetch`, `ask`
and `list_documents`. It also offers study prompts. Its address is
`https://<your-host>/api/mcp`.

| App | Where to add the address | Who can use it |
| --- | --- | --- |
| Claude (web and desktop) | Customize → Connectors → Add custom connector | All plans |
| ChatGPT (web) | Plugins → + → Add custom MCP server | Business, Enterprise and Edu workspaces |
| Gemini (web) | Settings → Connected Apps → Add a custom app | Personal Google accounts in the US |

Each app signs in with OAuth 2.1, using dynamic client registration and PKCE, so
users only paste the address and approve access. Any other MCP client can use a
personal API key. The operator sets `GRAPHRAG_PUBLIC_API_URL` once, and users
need nothing else. For setup details, plan limits and troubleshooting, see
[`docs/MCP.md`](docs/MCP.md).

## API

With the `production` profile, every request carries a session cookie (the web
app) or an API key (`Authorization: Bearer grk_…`). Behind the bundled proxy,
every path below is served under `/api`. Every endpoint can be tried
interactively at `/docs`.

```bash
graphrag apikey you@example.com   # mint a key for scripts
curl -X POST localhost:8000/query -H "Authorization: Bearer grk_…" \
     -H 'Content-Type: application/json' -d '{"question":"...","stream":false}'
```

| Area | Endpoints |
| --- | --- |
| Ask | `POST /query` (streams over SSE by default; takes a preset and, on a new thread, a shelf) · `POST /compare` · `POST /search` (retrieval only, no LLM) |
| Documents | `POST /ingest` (a path under `data/`, or an http(s) URL) · `POST /ingest/upload` · `GET /ingest/{job_id}` · `GET /ingest/{job_id}/events` (SSE) · `GET /ingest/files` · `DELETE /ingest/files/{file_id}` · `GET /ingest/drive-picker` |
| Conversations and shelves | `/threads` · `/threads/{id}` · `/threads/{id}/messages` · `GET /threads/{id}/live` (follow the answer being written, SSE) · `POST /threads/{id}/stop` · `/shelves` · `/shelves/{id}` · `/shelves/{id}/exam-papers` · `/shelves/presets` |
| Account | `/auth/signup` · `/auth/verify` · `/auth/login` · `/auth/logout` · `/auth/me` · `/auth/limits` · `/auth/keys` · `/auth/sessions` · `/auth/forgot-password` · `/auth/reset-password` · `/auth/change-password` |
| Own model key | `GET` · `PUT` · `PATCH` · `DELETE /auth/llm-key` · `POST /auth/llm-key/test` |
| AI apps (MCP) | `/mcp` · `/oauth/register` · `/oauth/authorize` · `/oauth/token` · `/oauth/revoke` · `/oauth/connections` · `/.well-known/oauth-protected-resource` · `/.well-known/oauth-authorization-server` |
| Pipeline inspector | `GET /trace/pipelines` · `POST /trace/query` · `GET /trace/runs` · `GET /trace/{id}` |
| Admin | `/admin/users` (and per-user detail, limits, graph, unlock, reset) · `/admin/limits` · `/admin/usage` · `/admin/models` · `/admin/system` · `/admin/audit` |
| Operations | `GET /health` · `GET /ready` · `GET /metrics` · `GET /usage` |

## Security and operations

The system is built to run as a controllable service, not just a demo.

- **Accounts.** Email and password, with a 6-digit code that proves the address
  before the account activates.
  - Sessions are server-side: the database stores only a hash of the token, and
    the cookie is httpOnly and SameSite=Lax.
  - The password that counts is the one sent with that code, so signing up with
    someone else's address first gives no way in.
  - Suspending an account ends its sessions and its API keys at once.
  - Signup and login answer the same way for known and unknown addresses.
  - Password reset, a revocable list of signed-in devices, per-IP limits on
    sign-in endpoints, and a lockout with exponential backoff. `make unlock`
    clears a lockout.
- **Enforced limits.** Messages per minute and per day, tokens per day and per
  month, documents, storage, indexed chunks and conversations. A refused
  request never reaches a model, and the 429 names the limit and when it resets.
- **Isolation.** Each account gets its own Neo4j corpus and its own DuckDB
  vector file. Ids are checked against their owner on every access, and a
  resource you don't own returns 404, so ids can't be probed.
- **Prompt-injection hardening.** Everything a tool returns is sanitised and
  wrapped in `<untrusted_data>` markers that the system prompt defines as
  evidence, never instructions. A chunk can't forge the closing marker. The
  answer style is a fixed choice, the model is checked against an allowlist,
  and thread ids are ownership-checked.
- **Encrypted model keys.** Users' own provider keys are sealed with AES-256-GCM
  under `GRAPHRAG_SECRETS_KEY`, which lives only in the server's `.env`. To
  rotate it, set `NEW,OLD`.
- **Closed ports.** Every container except the proxy binds to `127.0.0.1`, and
  `make ports` fails if one doesn't. That binding is the real control: `ufw deny`
  doesn't close a published container port.
- **Confined ingest.** A server-side path is fenced to `data/`, and URLs are
  fetched with a size cap.
- **Durable memory.** Conversation state lives in a LangGraph checkpointer in
  Postgres (Redis also works), so multi-turn context survives restarts.
- **Observability.** Prometheus metrics at `/metrics`, labelled by route
  template; usage events in Postgres behind the admin charts; structured logs;
  and optional llmlens tracing of every agent run.
- **Resource caps.** Every container has RAM and CPU limits set in `.env`. The
  defaults fit a 4 vCPU, 12 GB server with headroom.

## Deployment

`make up` runs the core stack. `make up-features` adds the guardrails service,
and `make deploy` adds the llmlens observability platform as well. Both are
standalone projects of mine, vendored under [`integrations/`](integrations/) and
off by default:
- [Guardrails & Safety Layer](https://github.com/mohamedshahrah/Guardrails-Safety-Layer-for-LLM-Apps)
  (`safety.enabled: true`)
- [llmlens](https://github.com/mohamedshahrah/LLMlens) (`observability.enabled: true`)

Both fail safe: a stock run is unchanged, and neither can take the app down. How
they connect is described in [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md).

**HTTPS.** A single Caddy container is the public entry point. It terminates TLS,
serves both web apps, and streams `/api/*` to the API. Set `SITE_ADDRESS` in
`.env`:

| `SITE_ADDRESS` | Result |
| --- | --- |
| `:80` (default) | Plain HTTP on port 80, for local development |
| `localhost` | HTTPS with Caddy's local self-signed CA |
| `rag.example.com` | HTTPS with automatic Let's Encrypt certificates (also set `TLS_EMAIL`) |

**CI/CD.** Every pull request runs the following checks, all of which must pass:
- unit, integration and migration tests
- image builds and smoke tests
- shell-script checks and deploy-script tests
- gitleaks, and a check that private names stay out of the repository

A green push to `main` deploys to the server after a person approves it in the
`production` environment. The deploy script then:
1. backs up the database
2. migrates it
3. checks the new release's health
4. rolls back automatically if that check fails

See [`docs/CI-CD.md`](docs/CI-CD.md). Server setup, backups and hardening are in
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Project layout

The code follows the two things the system does: **put documents in** and **get
answers out**.

```
src/graphrag/
├── core/            Domain types, errors and logging; everything else imports from here
├── config/          Layered settings: default.yaml < <profile>.yaml < environment
├── ingestion/       Loaders, chunking, entity and relation extraction, enrichment
├── ocr/             Vision-model and Tesseract OCR for scans and images
├── embeddings/      One Embedder interface; Ollama, API and in-process backends; Redis cache
├── storage/         GraphStore and VectorStore interfaces; Neo4j and DuckDB (one file per user)
├── retrieval/       Vector, graph and keyword legs, RRF fusion, reranking, overview questions
├── agent/           LangGraph agent, tools, prompts, presets and answer styles
│   └── review/      Citation review loop: critic and reviser
├── pipelines/       The ingest and query flows, end to end
├── llm/             Chat models for every provider; fallback chains with circuit breakers
├── safety/          Guardrails client: input and output screening
├── observability/   llmlens instrumentation (optional)
├── trace/           Step recorder behind the pipeline inspector
├── mcp/             MCP server, OAuth 2.1 provider, MCP client for outside tools
├── byok/            Users' own model keys, encrypted at rest
├── accounts/ db/ limits/ usage/   Accounts, Postgres models, quotas and metering
├── evals/           The eval harness behind `make eval`
├── api/             FastAPI app: routers, SSE streaming, metrics
├── container.py     Composition root: builds everything once from config
└── __main__.py      The `graphrag` command-line tool

frontend/            React + Vite chat app: chat, documents, account, connect, pipeline inspector
admin/               React + Vite admin console, served at /admin
integrations/        Vendored guardrails service and llmlens platform
configs/             YAML profiles: default, production, local, local-gemma, api
prompts/             The eleven job presets, one Markdown file each
migrations/          Alembic migrations for the Postgres schema
docker/              API and proxy images, Caddyfile
scripts/             eval, preflight, reembed, deploy, private-name check, demo
tests/               unit (no services needed), integration (Postgres), deploy (deploy.sh)
data/                The sample document and the eval suite
docs/                Architecture, configuration, providers, MCP, deployment, CI/CD
```

**Why it is shaped this way**

- **`core/` depends on nothing.** Types and errors sit at the bottom, so no two
  modules have to import each other to agree on what a `Chunk` is.
- **Every provider sits behind a small interface.** `Embedder`, `GraphStore`,
  `VectorStore`, `Reranker` and `OCREngine` each have one implementation per
  backend. Swapping Ollama for OpenAI takes one class and one config line.
- **`container.py` is the only place that knows how the pieces fit.** Heavy
  objects such as models and drivers load once, on first use, and every user
  shares them. That is why adding users costs almost no memory.
- **Ingest runs off the request.** Slow work (OCR, embedding, extraction) runs
  as a background task under a semaphore, so a large upload never blocks a chat
  stream. It stays in the API process because each user's DuckDB file needs a
  single owner. With the Neo4j vector provider, `GRAPHRAG_USE_WORKER=1` hands it
  to a separate worker instead.

New to the code? Read it in this order: `core/types.py`, `configs/default.yaml`,
`container.py`, then `pipelines/`. The unit tests run without Neo4j, Postgres or
Ollama, and many of them document a real failure mode.

## Documentation

| Document | What it covers |
| --- | --- |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | How the pieces fit: ingestion, answering, the inspector, memory, shelves, presets |
| [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) | Profiles, every setting, the one-line LLM switch, multi-user mode |
| [`docs/PROVIDERS.md`](docs/PROVIDERS.md) | Model providers, fallbacks, running locally on a small GPU |
| [`docs/MCP.md`](docs/MCP.md) | Connecting Claude, ChatGPT, Gemini and other MCP clients |
| [`docs/GOOGLE-DRIVE.md`](docs/GOOGLE-DRIVE.md) | Setting up Google Drive import |
| [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md) | The guardrails and llmlens integrations |
| [`docs/EVALUATION.md`](docs/EVALUATION.md) | The eval harness, suites and baselines |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Running on a server, backups, changing the embedding model |
| [`docs/CI-CD.md`](docs/CI-CD.md) | The CI checks and the approval-gated deploy |
| [`docs/OPTIMIZATION-NOTES.md`](docs/OPTIMIZATION-NOTES.md) | KV-cache and vector-quantization notes |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | How to contribute, and what the repository deliberately leaves out |
| [`PRODUCT.md`](PRODUCT.md) · [`DESIGN.md`](DESIGN.md) | The product brief and the design system |

## Development

```bash
make install     # editable install with the dev and extra providers
make test        # unit tests (no services needed)
make eval        # retrieval, gate, answer and guard evals (needs the stack up)
make lint        # ruff and mypy
make fmt         # auto-format
```

Integration tests need a real Postgres. They create and drop the schema
themselves, so they refuse any database whose name doesn't look disposable:

```bash
docker compose up -d postgres
docker compose exec postgres psql -U graphrag -d graphrag -c "CREATE DATABASE graphrag_test OWNER graphrag;"
GRAPHRAG_TEST_DATABASE_URL=postgresql://graphrag:change-me@localhost:5432/graphrag_test \
  pytest -m integration -q
```

The two web apps are separate builds. Both proxy `/api` to the backend on port
8000, so run the API alongside them:

```bash
cd frontend && npm install && npm run dev   # chat app, Vite on :5173
cd admin    && npm install && npm run dev   # admin console, Vite on :5174
make web                                    # build both
```

In production neither dev server is involved: `make up` builds both apps into
the proxy image.

New contributors should start with [`CONTRIBUTING.md`](CONTRIBUTING.md). Adding
an answer preset needs a single Markdown file and no Python.

## Roadmap

- Major front-end upgrades: React 19, Vite 8 and Tailwind 4. They are deferred
  because each needs code changes.
- Distributed tracing across the API, the worker and the guard.
- Quantized approximate-nearest-neighbour search for large shelves. DuckDB's
  exact cosine scan is honest and fast at today's per-user limits, but it is a
  scan. See [`docs/OPTIMIZATION-NOTES.md`](docs/OPTIMIZATION-NOTES.md).

## License

MIT. See [LICENSE](LICENSE).
