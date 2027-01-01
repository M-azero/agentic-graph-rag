// API client for the chat app. Requests carry the session cookie
// (`credentials: "include"`), so identity is server-issued rather than a header
// the page picks.
//
// The admin console is a separate app with its own client (admin/src/api.ts),
// so nothing here knows the /admin endpoints exist.
//
// Answers stream (`askLive`): steps and drafts arrive as the run goes, and one
// `final` event carries the answer that cleared the output guard. The drafts
// are provisional — the UI must always reconcile to `final`, which may retract
// (blocked) or rewrite (redacted, revised) what was shown. See the header of
// `src/graphrag/api/streaming.py` for the event contract.

export interface Source {
  chunk_id: string;
  source: string;
  snippet: string;
  score: number;
  retriever: string;
  /** The answer actually cites this one (set on live and recent answers). */
  cited?: boolean;
}

export interface SafetyInfo {
  action: string; // "block" | "flag" | "redacted" | "repaired"
  stage: string; // "input" | "output"
  reasons: string[];
}

export interface StoredFile {
  file_id: string;
  name: string;
  source: string;
  shelf_id: string | null;
  /** "uploaded" means the ingest has not finished yet — the row is written
   *  before the work starts. This is the durable answer to "did it work?":
   *  the upload job list lives only in component memory, so it is gone the
   *  moment the panel closes or the page reloads. */
  status: "uploaded" | "ingested" | "error";
  chunks: number;
  /** Also the trace id — an ingest is traced under its job id, so this is what
   *  opens the run in the pipeline inspector. Null for files ingested before
   *  the link was recorded. */
  job_id: string | null;
}

export interface FileList {
  files: StoredFile[];
  // Account-wide, even when the list is narrowed to one shelf: the file quota
  // is held once across every shelf.
  used: number;
  limit: number;
}

export interface ModelOption {
  model: string;
  label: string;
  provider: string;
}

/** One job the assistant can do. Served by the API so this list never has to
 *  be kept in sync by hand. */
export interface PresetOption {
  id: string;
  label: string;
  emoji: string;
  description: string;
}

/** A subject: its own documents, its own knowledge graph. `id` is null for the
 *  implicit default shelf of an account with no rows yet — send it back as-is,
 *  since null means "the default shelf" everywhere on the server. */
export interface ShelfInfo {
  id: string | null;
  name: string;
  slug: string;
  preset: string;
  is_default: boolean;
  files: number;
  // May answers on this shelf also use the server's outside tools?
  external_tools?: boolean;
}

// A past exam paper, as it was read from its file. What the paper does not say
// is an empty string.
export interface ShelfPaper {
  file: string;
  course: string;
  lecturer: string;
  year: string;
  term: string;
  kind: string;
  total_marks: number | null;
  questions: number;
}

export interface ShelfPapers {
  papers: ShelfPaper[];
  // Documents nobody has checked for a past paper yet.
  unread: number;
  // They are being checked now.
  reading: boolean;
}

// One outside service (web search, a wiki...) the operator offers. A shelf's
// owner decides whether that shelf may use them.
export interface OutsideToolServer {
  name: string;
  description: string;
  status: string;
  tools: string[];
}

export interface Me {
  user_id: string;
  email: string;
  role: string;
  tenant_id: string;
  authenticated: boolean;
  models: ModelOption[];
  default_model: string;
  presets: PresetOption[];
}

export interface ThreadInfo {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  // Fixed when the conversation is created; the server ignores any other shelf
  // sent with a question on this thread.
  shelf_id: string | null;
  /** An answer is being written in it right now, whoever asked for it. */
  answering?: boolean;
}

export interface MessageInfo {
  id: number;
  role: "user" | "assistant";
  content: string;
  sources: Source[];
  model: string;
  created_at: string;
}

export interface LimitsInfo {
  limits: Record<string, number>;
  usage: Record<string, number>;
  files_used: number;
  storage_used_mb: number;
  threads_used: number;
}

export interface ApiKeyInfo {
  id: number;
  label: string;
  created_at: string;
  last_used_at: string | null;
}

const API = "/api";

/** A 429 carries the structured limit detail the quota banner renders. */
export interface LimitDetail {
  code: string;
  limit: string;
  used: number;
  max: number;
  retry_after: number;
  message: string;
}

export class ApiError extends Error {
  status: number;
  code?: string;
  limit?: LimitDetail;

  constructor(message: string, status: number, code?: string, limit?: LimitDetail) {
    super(message);
    this.status = status;
    this.code = code;
    this.limit = limit;
  }
}

// Dev builds may still identify with a header when the server has auth off.
// Production never sends it: with auth on the server ignores it entirely.
const DEV_USER_KEY = "graphrag_dev_user";

function headers(extra: Record<string, string> = {}): Record<string, string> {
  const h: Record<string, string> = { ...extra };
  if (import.meta.env.DEV) {
    const devUser = localStorage.getItem(DEV_USER_KEY);
    if (devUser) h["X-User-Id"] = devUser;
  }
  return h;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    credentials: "include",
    headers: headers(init.headers as Record<string, string>),
  });
  return jsonOrThrow<T>(res);
}

function json(body: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

// Every non-streaming call goes through this. Without it an error response
// parses as success with all fields undefined — a rejected upload showed
// "queued" forever while polling /ingest/undefined for eternity.
async function jsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    let code: string | undefined;
    let limit: LimitDetail | undefined;
    try {
      const body = await res.json();
      const d = body?.detail;
      if (typeof d === "string") {
        detail = d;
      } else if (d && typeof d === "object") {
        detail = d.message ?? JSON.stringify(d);
        code = d.code;
        if (d.code === "limit_exceeded") limit = d as LimitDetail;
      }
    } catch {
      /* non-JSON error body — keep the status line */
    }
    throw new ApiError(detail, res.status, code, limit);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

// -- auth ---------------------------------------------------------------------

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string | null;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}

interface Ack {
  ok: boolean;
  message: string;
}

export const auth = {
  me: () => request<Me>("/auth/me"),
  signup: (email: string, password: string) =>
    request<Ack>("/auth/signup", json({ email, password })),
  // The password goes with the code: whoever holds the code owns the address, so
  // theirs is the password the account opens with.
  verify: (email: string, code: string, password: string) =>
    request<Me>("/auth/verify", json({ email, code, password })),
  resend: (email: string) => request<Ack>("/auth/resend", json({ email })),
  login: (email: string, password: string) =>
    request<Me>("/auth/login", json({ email, password })),
  logout: () => request<{ ok: boolean }>("/auth/logout", { method: "POST" }),
  limits: () => request<LimitsInfo>("/auth/limits"),

  // Passwords. The server answers forgotPassword identically for every address,
  // so there is nothing here to branch on — and nothing to leak.
  forgotPassword: (email: string) => request<Ack>("/auth/forgot-password", json({ email })),
  resetPassword: (email: string, code: string, password: string) =>
    request<Ack>("/auth/reset-password", json({ email, code, password })),
  changePassword: (current_password: string, new_password: string) =>
    request<Ack>("/auth/change-password", json({ current_password, new_password })),
  // Erases the account and everything in it. The server asks for the password
  // again, and clears the session cookie on success.
  deleteAccount: (password: string) => request<Ack>("/auth/delete-account", json({ password })),

  // Signed-in devices.
  sessions: () => request<{ sessions: SessionInfo[] }>("/auth/sessions"),
  revokeSession: (id: string) =>
    request<Ack>(`/auth/sessions/${id}`, { method: "DELETE" }),
  revokeOtherSessions: () => request<Ack>("/auth/sessions/revoke-all", { method: "POST" }),

  listKeys: () => request<{ keys: ApiKeyInfo[] }>("/auth/keys"),
  createKey: (label: string) =>
    request<{ id: number; api_key: string }>("/auth/keys", json({ label })),
  revokeKey: (id: number) => request<{ ok: boolean }>(`/auth/keys/${id}`, { method: "DELETE" }),
};

// -- your own model key -------------------------------------------------------

export interface LLMProviderOption {
  id: string;
  label: string;
  base_url: string;
  example_model: string;
  note: string;
}

/** A saved key as the server describes it. There is no field for the key
 *  itself: once saved it never comes back, only its last four characters. */
export interface LLMKeyInfo {
  provider: string;
  base_url: string;
  model: string;
  key_hint: string;
  enabled: boolean;
  last_used_at: string | null;
  last_error: string | null;
  updated_at: string | null;
}

export interface LLMKeyUsage {
  today_input: number;
  today_output: number;
  month_input: number;
  month_output: number;
  month_questions: number;
}

export interface LLMKeyState {
  available: boolean;
  reason: string;
  providers: LLMProviderOption[];
  key: LLMKeyInfo | null;
  usage: LLMKeyUsage;
}

export interface LLMKeyTest {
  ok: boolean;
  latency_ms: number;
  message: string;
}

export interface LLMKeySave {
  provider: string;
  model: string;
  base_url?: string | null;
  api_key?: string | null;
  enabled?: boolean;
  test?: boolean;
}

function send(method: string, body?: unknown): RequestInit {
  return body === undefined
    ? { method }
    : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export const llmKey = {
  get: () => request<LLMKeyState>("/auth/llm-key"),
  save: (body: LLMKeySave) =>
    request<{ key: LLMKeyInfo; test: LLMKeyTest | null }>("/auth/llm-key", send("PUT", body)),
  test: () => request<LLMKeyTest>("/auth/llm-key/test", send("POST")),
  toggle: (enabled: boolean) => request<LLMKeyInfo>("/auth/llm-key", send("PATCH", { enabled })),
  remove: () => request<Ack>("/auth/llm-key", send("DELETE")),
};

// -- connected AI apps (MCP) ----------------------------------------------------

/** What the consent page shows: who is asking, and where the answer goes. */
export interface ConsentRequest {
  client_name: string;
  /** The host the browser returns to — the part a lookalike name cannot fake. */
  redirect_host: string;
  /** web: an https site. local: a program on this computer. app: a desktop
   *  app's own link scheme. */
  redirect_kind: "web" | "local" | "app";
  wants_write: boolean;
  account: string;
}

export interface AppConnection {
  id: string;
  name: string;
  scopes: string[];
  redirect_hosts: string[];
  created_at: number | null;
  last_used_at: number | null;
}

export interface ConnectionsState {
  /** Null when the server has no public address configured: OAuth is off,
   *  and apps can still connect with an API key. */
  mcp_url: string | null;
  oauth: boolean;
  tools: string[];
  /** Study prompts the user can pick by name in a connected app. */
  prompts?: { name: string; title: string }[];
  connections: AppConnection[];
}

const consentPath = (id: string) => `/oauth/requests/${encodeURIComponent(id)}`;

export const connectedApps = {
  list: () => request<ConnectionsState>("/oauth/connections"),
  disconnect: (id: string) =>
    request<{ ok: boolean }>(`/oauth/connections/${encodeURIComponent(id)}`, send("DELETE")),
  consent: (id: string) => request<ConsentRequest>(consentPath(id)),
  approve: (id: string, allowWrite: boolean) =>
    request<{ redirect_to: string }>(
      `${consentPath(id)}/approve`,
      send("POST", { allow_write: allowWrite }),
    ),
  deny: (id: string) => request<{ redirect_to: string }>(`${consentPath(id)}/deny`, send("POST")),
};

// -- conversations ------------------------------------------------------------

export const threads = {
  list: () => request<{ threads: ThreadInfo[] }>("/threads"),
  create: (title = "New chat", shelfId?: string | null) =>
    request<ThreadInfo>("/threads", json({ title, shelf_id: shelfId ?? null })),
  rename: (id: string, title: string) =>
    request<ThreadInfo>(`/threads/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }),
  remove: (id: string) => request<{ ok: boolean }>(`/threads/${id}`, { method: "DELETE" }),
  messages: (id: string) =>
    request<{ thread: ThreadInfo; messages: MessageInfo[] }>(`/threads/${id}/messages`),
  /** Stop the answer being written in it. Closing the stream does not: an
   *  answer goes on without its reader. */
  stop: (id: string) => request<Ack>(`/threads/${id}/stop`, { method: "POST" }),
};

// -- shelves ------------------------------------------------------------------

export const shelves = {
  list: () =>
    request<{
      shelves: ShelfInfo[];
      max_shelves: number;
      outside_tools?: OutsideToolServer[];
    }>("/shelves"),
  create: (name: string, preset: string) =>
    request<ShelfInfo>("/shelves", json({ name, preset })),
  // `id` may be "default": the server makes the default shelf's row if the
  // account has none yet.
  update: (
    id: string,
    patch: { name?: string; preset?: string; external_tools?: boolean },
  ) =>
    request<ShelfInfo>(`/shelves/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
  // Destructive: takes the shelf's documents and its whole knowledge graph
  // with it. The caller confirms first.
  remove: (id: string) =>
    request<{ id: string; chunks_removed: number; files_removed: number }>(
      `/shelves/${id}`,
      { method: "DELETE" },
    ),
  // The past papers a new exam would follow.
  examPapers: (id: string) => request<ShelfPapers>(`/shelves/${id}/exam-papers`),
  // Exam shelves: read the past papers added before the shelf was one. Runs
  // in the background; `files` is how many will be looked at.
  readPapers: (id: string) =>
    request<{ files: number }>(`/shelves/${id}/read-papers`, { method: "POST" }),
};

// -- documents ----------------------------------------------------------------

/** Upload one file. XHR rather than fetch because fetch cannot report upload
 *  progress, and a large PDF on a slow link is exactly when a bar matters. */
export function uploadFile(
  file: File,
  shelfId?: string | null,
  onProgress?: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<{ job_id: string }> {
  const form = new FormData();
  form.append("file", file);
  const query = shelfId ? `?shelf_id=${encodeURIComponent(shelfId)}` : "";
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/ingest/upload${query}`);
    xhr.withCredentials = true;
    for (const [k, v] of Object.entries(headers())) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded / e.total);
    };
    xhr.onerror = () => reject(new ApiError("Network error while uploading.", 0));
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    xhr.onload = () => {
      // Route the response through the same error handling as every other
      // call, so a 413 or a 429 with its quota detail reads identically.
      const res = new Response(xhr.responseText || null, {
        status: xhr.status,
        statusText: xhr.statusText,
        headers: { "Content-Type": "application/json" },
      });
      jsonOrThrow<{ job_id: string }>(res).then(resolve, reject);
    };
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(form);
  });
}

/** What the browser needs to open Google's file picker. */
export interface DrivePickerConfig {
  client_id: string;
  api_key: string;
  app_id: string;
  /** The largest file this account may upload, in MB. */
  max_file_mb: number;
}

/** Null when this server has no Google project set up for Drive import. */
// -- privacy policy and terms ---------------------------------------------------

export type LegalProcessor = { name: string; based_in: string; purpose: string };

export type LegalFacts = {
  operator: string | null;
  contact_email: string | null;
  country: string | null;
  hosting: string | null;
  processors: LegalProcessor[];
  web_search: boolean;
  drive_import: boolean;
  trace_minutes: number;
  backup_days: number;
};

/** Read from the running configuration, so the pages list the services this
 * deployment really uses. Public: no sign-in needed. */
export const legalFacts = () => request<LegalFacts>("/legal");

export async function drivePickerConfig(): Promise<DrivePickerConfig | null> {
  try {
    return await request<DrivePickerConfig>("/ingest/drive-picker");
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

/** What `/ingest/{id}` and its event stream report about one job. */
export interface IngestJob {
  job_id?: string;
  status: string;
  chunks?: number;
  entities?: number;
  detail?: string;
}

export const ingestStatus = (jobId: string) => request<IngestJob>(`/ingest/${jobId}`);

export const listFiles = (shelfId?: string | null) =>
  request<FileList>(
    shelfId ? `/ingest/files?shelf_id=${encodeURIComponent(shelfId)}` : "/ingest/files",
  );

export const deleteFile = (fileId: string) =>
  request<{ chunks_removed: number }>(`/ingest/files/${fileId}`, { method: "DELETE" });

// -- streams ------------------------------------------------------------------
//
// Three server-sent event streams share one reader: the live answer, the
// inspector's traced run, and an ingest's progress.

/** One block of the pipeline, as the registry declares it. */
export interface PipelineNode {
  name: string;
  label: string;
  kind: string;
  source: string;
  summary: string;
  repeats: boolean;
  optional: boolean;
}

export interface PipelineGraph {
  pipeline: string;
  nodes: PipelineNode[];
  edges: { from: string; to: string }[];
}

/** One block of the pipeline, as it actually ran. */
export interface TraceStep {
  id: string;
  parent_id: string | null;
  name: string;
  label: string;
  kind: string;
  status: "running" | "ok" | "error" | "skipped";
  started_ms: number;
  ended_ms: number | null;
  duration_ms: number | null;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  meta: Record<string, unknown>;
  error: string | null;
}

export interface TraceRecord {
  trace_id: string;
  pipeline: string;
  status: string;
  title: string;
  started_at: number;
  duration_ms: number;
  steps: TraceStep[];
  meta: Record<string, unknown>;
}

export interface TraceRunSummary {
  trace_id: string;
  pipeline: string;
  title: string;
  status: string;
  duration_ms: number;
  steps: number;
  at: number;
}

export interface TraceAnswer {
  trace_id: string;
  answer: string;
  sources: Source[];
  safety: SafetyInfo | null;
  outcome: string;
}

function parseEvent(raw: string): { event: string; data: string } {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).replace(/^ /, ""));
  }
  return { event, data: dataLines.join("\n") };
}

/** Read an SSE response frame by frame.
 *
 *  The server ends lines with CRLF (sse-starlette's default), so frames are
 *  split only after normalising line endings — splitting raw text on "\n\n"
 *  never matches "\r\n\r\n", and every frame would wait for the stream to
 *  close. A trailing "\r" is held back: its "\n" may be in the next chunk.
 *
 *  `quietMs` gives up on a stream that says nothing for that long. The server
 *  sends a heartbeat every 15 seconds, so silence means the connection is dead
 *  even when nobody closed it: a laptop that slept, a phone that changed
 *  networks. Without it such a read waits for ever. */
async function readEvents(
  res: Response,
  onEvent: (event: string, data: string) => void,
  quietMs?: number,
): Promise<void> {
  // An error response is JSON, not a stream: run it through the same handling
  // every other call uses so a 429 still carries its quota detail.
  if (!res.ok) await jsonOrThrow(res);
  if (!res.body) throw new Error("No response stream");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let held = "";

  const flush = (final: boolean) => {
    let text = held + buffer;
    held = "";
    if (!final && text.endsWith("\r")) {
      held = "\r";
      text = text.slice(0, -1);
    }
    const frames = text.replace(/\r\n|\r/g, "\n").split("\n\n");
    buffer = final ? "" : (frames.pop() ?? "");
    for (const raw of frames) {
      if (!raw.trim()) continue;
      const { event, data } = parseEvent(raw);
      onEvent(event, data);
    }
  };

  while (true) {
    const { done, value } = await beforeQuiet(reader.read(), quietMs, () => void reader.cancel());
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    flush(false);
  }
  buffer += decoder.decode();
  flush(true);
}

function beforeQuiet<T>(work: Promise<T>, ms: number | undefined, giveUp: () => void): Promise<T> {
  if (!ms) return work;
  let timer = 0;
  const quiet = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => {
      reject(new Error("The connection went quiet."));
      giveUp();
    }, ms);
  });
  return Promise.race([work, quiet]).finally(() => window.clearTimeout(timer));
}

export interface TraceHandlers {
  onStep: (step: TraceStep) => void;
  onAnswer: (answer: TraceAnswer) => void;
}

/** Run one real question with the inspector watching. Resolves when the run
 *  ends; rejects on an `error` event or a non-2xx response. */
export async function traceQuery(
  body: { question: string; preset?: string; model?: string; shelf_id?: string | null },
  handlers: TraceHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API}/trace/query`, {
    method: "POST",
    credentials: "include",
    headers: headers({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
    signal,
  });
  await readEvents(res, (event, data) => {
    if (event === "step") handlers.onStep(JSON.parse(data) as TraceStep);
    else if (event === "answer") handlers.onAnswer(JSON.parse(data) as TraceAnswer);
    else if (event === "error") throw new Error(data);
  });
}

// -- the live answer ------------------------------------------------------------

/** Two heartbeats missed and some room: the stream is dead. */
const QUIET_MS = 40_000;

/** What a run settled on. Always wins over whatever was streamed. */
export interface LiveFinal {
  answer: string;
  sources: Source[];
  safety: SafetyInfo | null;
  /** ok | flagged | refused | off_topic | blocked | redacted | repaired
   *  | chat | declined (the last two: the router replied, nothing retrieved) */
  outcome: string;
  /** The run in the pipeline inspector, when tracing is on. */
  trace_id: string | null;
}

export interface LiveHandlers {
  onStep?: (step: TraceStep) => void;
  onTool?: (name: string) => void;
  /** A new draft starts; drop the text shown so far. `kind` is "answer" or
   *  "revision" (the review loop rewriting a draft it rejected). */
  onDraft?: (kind: string) => void;
  onToken?: (text: string) => void;
  /** The whole current draft, when masking had to rewrite text already sent. */
  onReplace?: (text: string) => void;
  onFinal: (final: LiveFinal) => void;
  /** The run failed; `message` is fit to show. */
  onError: (message: string) => void;
  /** Somebody stopped it: this page, another one, or the chat's deletion. */
  onStopped: () => void;
}

export interface LiveQuestion {
  question: string;
  preset: string;
  model?: string;
  shelf_id?: string | null;
  /** A study command (quiz, flashcards, mock...): the server writes the
   *  instructions, and `question` is what was typed. */
  command?: string;
}

/** Ask a question and stream the run. Resolves when the stream ends, however
 *  the run did (a stream that ends without `onFinal`, `onError` or `onStopped`
 *  was cut); rejects on a non-2xx response (a 429 carries its limit) or when
 *  the connection fails. */
export async function askLive(
  body: LiveQuestion & { thread_id: string },
  handlers: LiveHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API}/query`, {
    method: "POST",
    credentials: "include",
    headers: headers({ "Content-Type": "application/json", Accept: "text/event-stream" }),
    body: JSON.stringify({
      question: body.question,
      preset: body.preset,
      thread_id: body.thread_id,
      stream: true,
      ...(body.model ? { model: body.model } : {}),
      // Only read for the first turn of a new conversation — after that the
      // thread's own shelf wins, so a stale picker can't redirect a question.
      ...(body.shelf_id ? { shelf_id: body.shelf_id } : {}),
      ...(body.command ? { command: body.command } : {}),
    }),
    signal,
  });
  await relay(res, handlers);
}

/** Follow an answer already being written in a conversation, from its first
 *  word. Rejects with a 404 when nothing is. */
export async function followLive(
  threadId: string,
  handlers: LiveHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API}/threads/${encodeURIComponent(threadId)}/live`, {
    credentials: "include",
    headers: headers({ Accept: "text/event-stream" }),
    signal,
  });
  await relay(res, handlers);
}

async function relay(res: Response, handlers: LiveHandlers): Promise<void> {
  await readEvents(res, (event, data) => {
    switch (event) {
      case "step":
        handlers.onStep?.(JSON.parse(data) as TraceStep);
        break;
      case "tool":
        handlers.onTool?.(data);
        break;
      case "draft":
        handlers.onDraft?.((JSON.parse(data) as { kind: string }).kind);
        break;
      case "token":
        handlers.onToken?.(data);
        break;
      case "replace":
        handlers.onReplace?.(data);
        break;
      case "final":
        handlers.onFinal(JSON.parse(data) as LiveFinal);
        break;
      case "error":
        handlers.onError(data || "The answer failed.");
        break;
      case "stopped":
        handlers.onStopped();
        break;
    }
  }, QUIET_MS);
}

// -- an ingest, as it happens ---------------------------------------------------

export interface IngestHandlers {
  onStatus: (job: IngestJob) => void;
  onStep?: (step: TraceStep) => void;
}

/** Follow one ingest until it settles. Resolves on `done`. */
export async function followIngest(
  jobId: string,
  handlers: IngestHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API}/ingest/${encodeURIComponent(jobId)}/events`, {
    credentials: "include",
    headers: headers({ Accept: "text/event-stream" }),
    signal,
  });
  await readEvents(res, (event, data) => {
    if (event === "status") {
      const job = JSON.parse(data) as IngestJob | null;
      if (job) handlers.onStatus(job);
    } else if (event === "step") {
      handlers.onStep?.(JSON.parse(data) as TraceStep);
    }
  });
}

export const trace = {
  pipelines: () => request<{ pipelines: PipelineGraph[] }>("/trace/pipelines"),
  runs: () => request<{ runs: TraceRunSummary[] }>("/trace/runs"),
  read: (id: string) => request<TraceRecord>(`/trace/${encodeURIComponent(id)}`),
};
