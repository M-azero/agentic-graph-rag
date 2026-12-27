# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Three groups, weighted equally (confirmed 2026-12-03):

- **Learners** studying their own notes and course files — one shelf per subject, often in Study mode.
- **Professionals and small teams** asking real questions of work documents: reports, specs, contracts, handbooks.
- **Developers and recruiters** evaluating the project itself — they want to see how a graph-RAG agent works inside, not only what it answers.

Every screen has to serve a first-time visitor who wants to understand the mechanism and a returning user who wants an answer quickly.

## Product Purpose

Answer questions over a person's own documents, grounded and cited, by combining a vector index (meaning) with a knowledge graph (relationships), and letting a tool-using agent decide how to search. Success is a correct, cited answer — or an honest refusal when the documents do not say.

## Positioning

**You can see it think.** The pipeline is not hidden behind a spinner: every stage a question passes through — input guard, relevance gate, agent, the three retrieval legs (vector, graph, keyword), fusion, rerank, citation check, output guard — is recorded per run and shown as it happens. No neighbouring chat-with-your-docs product can truthfully show this, because it is backed by a real per-run step recorder (`graphrag.trace`), not an animation.

Second: it is closed-domain. A relevance gate and a strict prompt mean it answers from the corpus or refuses; it never falls back on the model's general knowledge.

## Operating Context

- Sign up (open registration), verify by e-mail code, sign in.
- Create **shelves** (one subject each: its own documents, its own knowledge graph) and pick a **mode** per shelf (presets served by the API, e.g. General, Study).
- Upload documents: PDF, Word, Slides, Excel, CSV, JSON, HTML, text, images (OCR). Ingest runs load → chunk → embed → extract entities → resolve duplicates → summarise communities. Takes seconds to minutes per file.
- Ask in **Chat** (threads per shelf, model picker, mode picker). Answers stream live; steps light up as they run; sources are cited.
- Open the **Pipeline inspector** to run a question with every block visible, or to replay a finished run (including an ingest) by id.
- **Account**: password, signed-in devices, API keys, usage against limits (tokens per day, files, storage, threads).
- A separate admin console (`admin/`) exists for operators; out of scope for the user app.

## Capabilities and Constraints

- Frontend: React 18 + Vite + TypeScript + Tailwind, in `frontend/`. App name, contact e-mail and source URL are build-time values (`__APP_NAME__`, `__CONTACT_EMAIL__`, `__SOURCE_URL__`), so a deployment's name never appears in this repository.
- Answers stream token by token (`POST /query` with `stream: true`). The stream is provisional: the review loop may replace a draft with a revision, and the output guard may **retract** (block) or **rewrite** (redact) it. One `final` event carries the answer that stands; the UI must always reconcile to it and say why when it differs. Only the final text is stored.
- Pipeline steps stream on chat and inspector runs (`step` events); ingest progress streams from `GET /ingest/{id}/events`.
- Quotas: tokens per day (~10k per question), files, storage, threads. A 429 carries a structured limit detail to show.
- Safety layer and observability are optional features; when safety is off the guard steps report "skipped", not absent.
- Tracing can be switched off server-side (`trace.enabled: false`); the pipeline surfaces then 404 and the chat must still work without steps.

## Brand Commitments

- Visual theme inspired by a **nebula** — the user's binding direction (2026-12-03): everything interactive, sliding and streaming; the pipeline diagram reshaped as a nebula-like form that lights up at each step and can be explored.
- Plain, direct copy. The existing landing copy ("Answers that know how your documents connect.") is the product's own voice.

## Evidence on Hand

- Real calibration data in `README.md`: relevance-gate scores for in-topic (0.70–0.89) vs off-topic (0.11–0.20) questions, measured with Cohere rerank-v4.
- Real pipeline structure: `src/graphrag/trace/steps.py` (node names, labels, kinds, edges) — the diagram is drawn from it.
- Source code link and optional contact e-mail.
- **None** of: customer logos, testimonials, user counts, benchmarks beyond the calibration table, pricing. Do not invent them.

## Product Principles

1. **Show the work.** Any wait is an opportunity to show what the system is actually doing; never a bare spinner where a real step exists.
2. **The guarded answer is the truth.** Streaming is provisional; the UI makes the final answer, and any retraction or rewrite, unmistakable.
3. **Grounded or silent.** Citations are first-class; refusals are honest and never dressed up as errors.
4. **One subject at a time.** Shelves scope everything — documents, conversations, the graph.

## Accessibility & Inclusion

No product-specific standard set; WCAG 2.2 AA is the floor. Motion-heavy theme means `prefers-reduced-motion` must collapse the nebula to a still image and the streams to plain text updates.
