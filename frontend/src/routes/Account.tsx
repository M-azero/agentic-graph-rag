import clsx from "clsx";
import {
  Check,
  Copy,
  Cpu,
  Globe,
  KeyRound,
  Monitor,
  Plug,
  Plus,
  Trash2,
  TriangleAlert,
  Unplug,
} from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";

import {
  auth,
  connectedApps,
  llmKey,
  shelves,
  trace,
  type ApiKeyInfo,
  type ConnectionsState,
  type LLMKeyState,
  type LimitsInfo,
  type OutsideToolServer,
  type SessionInfo,
  type ShelfInfo,
  type TraceRunSummary,
} from "../api";
import { KIND, RunsChart, formatWhen, kindOf } from "../components/RunsChart";
import {
  Alert,
  Button,
  Field,
  Input,
  Meter,
  Panel,
  PanelTitle,
  Select,
  Skeleton,
  Tag,
} from "../components/ui";
import { useAuth } from "../lib/auth";
import { formatMs } from "../lib/pipeline";

export default function Account() {
  const { me } = useAuth();
  const [info, setInfo] = useState<LimitsInfo | null>(null);
  const [runs, setRuns] = useState<TraceRunSummary[] | null>(null);
  const [keys, setKeys] = useState<ApiKeyInfo[]>([]);
  const [sessions, setSessions] = useState<SessionInfo[] | null>(null);
  const [error, setError] = useState("");

  // allSettled, not all: these panels are independent, and with Promise.all
  // one failing endpoint blanks the rest. During a rollout the served bundle
  // can be newer than the API it talks to — a 404 from one new route must not
  // take the whole page down.
  async function load() {
    const [limits, keyList, sessionList, runList] = await Promise.allSettled([
      auth.limits(),
      auth.listKeys(),
      auth.sessions(),
      trace.runs(),
    ]);
    if (limits.status === "fulfilled") setInfo(limits.value);
    if (keyList.status === "fulfilled") setKeys(keyList.value.keys);
    setSessions(sessionList.status === "fulfilled" ? sessionList.value.sessions : []);
    // Tracing can be switched off; then there is simply no activity to show.
    setRuns(runList.status === "fulfilled" ? runList.value.runs : []);

    const failed = [limits, keyList, sessionList].find((r) => r.status === "rejected");
    setError(
      failed && failed.status === "rejected"
        ? failed.reason instanceof Error
          ? failed.reason.message
          : "Some of your account details could not be loaded."
        : "",
    );
  }

  useEffect(() => {
    void load();
  }, []);

  const limits = info?.limits ?? {};
  const usage = info?.usage ?? {};
  const monthUsed = usage.tokens_this_month ?? 0;
  const monthMax = limits.tokens_per_month ?? 0;

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex max-w-5xl flex-col gap-4 px-1 pb-10 pt-4 sm:px-4">
        <header className="flex flex-wrap items-end justify-between gap-3 px-1 pb-2">
          <div>
            <h1 className="display text-3xl">Account</h1>
            <p className="mt-1 text-sm text-muted">
              {me?.email}
              {me?.role === "admin" && (
                <>
                  {" "}
                  <Tag>admin</Tag>
                </>
              )}
            </p>
          </div>
        </header>

        {error && <Alert>{error}</Alert>}

        <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
          {/* The one number this page leads with: the monthly token budget is
              what decides whether the next question can be asked. */}
          <Panel className="flex flex-col justify-between">
            <PanelTitle hint="Questions, reading documents and reviews all draw on it.">
              This month
            </PanelTitle>
            {!info ? (
              <Skeleton className="h-16 w-48" />
            ) : (
              <div>
                <p className="text-[3.25rem] font-semibold leading-none tracking-[-0.03em] text-strong">
                  {compact(monthUsed)}
                </p>
                <p className="mt-2 text-sm text-muted">
                  tokens used{monthMax > 0 && <> of {compact(monthMax)}</>}
                  {monthMax > 0 && `, ${Math.max(0, Math.round(100 - (monthUsed / monthMax) * 100))}% left`}
                </p>
                {monthMax > 0 && <MonthBar used={monthUsed} max={monthMax} />}
              </div>
            )}
          </Panel>

          <Panel>
            <PanelTitle hint="Limits reset on their own; documents and storage free up when you delete files.">
              Limits
            </PanelTitle>
            {!info ? (
              <div className="space-y-4">
                {[0, 1, 2, 3].map((i) => (
                  <Skeleton key={i} className="h-5 w-full" />
                ))}
              </div>
            ) : (
              <div className="flex flex-col gap-4">
                <Meter label="Messages today" used={usage.messages_today ?? 0} max={limits.messages_per_day ?? 0} />
                <Meter label="Tokens today" used={usage.tokens_today ?? 0} max={limits.tokens_per_day ?? 0} />
                <Meter label="Documents" used={info.files_used} max={limits.max_files ?? 0} />
                <Meter
                  label="Storage"
                  used={Math.round(info.storage_used_mb)}
                  max={limits.max_storage_mb ?? 0}
                  unit=" MB"
                />
                <Meter label="Conversations" used={info.threads_used} max={limits.max_threads ?? 0} />
              </div>
            )}
          </Panel>
        </div>

        <OwnModelPanel />

        <ConnectedAppsPanel />

        <OutsideToolsPanel />

        <Panel>
          <PanelTitle hint="How long each recent run took. Select one to open it in the inspector.">
            Recent runs
          </PanelTitle>
          {runs === null ? (
            <Skeleton className="h-44 w-full" />
          ) : runs.length === 0 ? (
            <p className="text-sm text-muted">
              Nothing yet. Ask a question or add a document and its run appears here.
            </p>
          ) : (
            <>
              <RunsChart runs={runs} />
              <RunsTable runs={runs} />
            </>
          )}
        </Panel>

        <div className="grid gap-4 lg:grid-cols-2">
          <KeysPanel keys={keys} onChanged={load} onError={setError} />
          <SessionsPanel sessions={sessions} onChanged={load} onError={setError} />
        </div>

        <PasswordPanel onChanged={load} />

        <DeleteAccountPanel />

        <p className="px-1 text-sm text-muted">
          How your data is handled:{" "}
          <Link to="/privacy" className="underline decoration-line/30 underline-offset-[3px] hover:text-strong">
            privacy policy
          </Link>{" "}
          and{" "}
          <Link to="/terms" className="underline decoration-line/30 underline-offset-[3px] hover:text-strong">
            terms
          </Link>
          .
        </p>
      </div>
    </div>
  );
}

/** Deleting the account, for good. Two steps (open, then confirm with the
 *  password and a typed word), because there is no undo: the server erases
 *  every store at once, and the nightly backups age out within a month. */
function DeleteAccountPanel() {
  const { me } = useAuth();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [word, setWord] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ready = password.length > 0 && word.trim().toLowerCase() === "delete";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setError("");
    setBusy(true);
    try {
      await auth.deleteAccount(password);
      // The session is gone with the account: a full load lands on the home
      // page signed out, with nothing cached from before.
      window.location.assign("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete your account.");
      setBusy(false);
    }
  }

  return (
    <Panel className="border-danger/25">
      <PanelTitle hint="Erases your documents, shelves, conversations, keys, connected apps and usage, then the account itself. There is no undo.">
        Delete account
      </PanelTitle>
      {!open ? (
        <Button variant="danger" onClick={() => setOpen(true)}>
          Delete my account…
        </Button>
      ) : (
        <form onSubmit={submit} className="space-y-3">
          <p className="text-sm text-body">
            This deletes <strong className="text-strong">{me?.email}</strong> and everything in it. To confirm,
            enter your password and type <strong className="text-strong">delete</strong>.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Password" htmlFor="del-password">
              <Input
                id="del-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
            </Field>
            <Field label='Type "delete"' htmlFor="del-word">
              <Input
                id="del-word"
                value={word}
                onChange={(e) => setWord(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                required
              />
            </Field>
          </div>
          {error && <Alert>{error}</Alert>}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" variant="danger" loading={busy} disabled={!ready}>
              Delete everything
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                setOpen(false);
                setPassword("");
                setWord("");
                setError("");
              }}
              disabled={busy}
            >
              Cancel
            </Button>
          </div>
        </form>
      )}
    </Panel>
  );
}

/** The chart's table view: every value, readable without a pointer. */
function RunsTable({ runs }: { runs: TraceRunSummary[] }) {
  const [open, setOpen] = useState(false);
  const shown = open ? runs : runs.slice(0, 5);
  return (
    <div className="mt-6">
      <table className="w-full table-fixed text-sm">
        <caption className="sr-only">Recent runs, newest first</caption>
        <thead>
          <tr className="text-left text-xs text-muted">
            <th className="pb-2 font-normal">Run</th>
            <th className="hidden w-40 pb-2 font-normal sm:table-cell">Kind</th>
            <th className="w-20 pb-2 text-right font-normal">Took</th>
            <th className="hidden w-32 pb-2 text-right font-normal sm:table-cell">When</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => {
            const k = KIND[kindOf(r.pipeline)];
            return (
              <tr key={r.trace_id} className="border-t border-line/10">
                <td className="max-w-0 py-2 pr-3">
                  <Link
                    to={`/pipeline?run=${encodeURIComponent(r.trace_id)}`}
                    className="flex items-center gap-2 text-body hover:text-strong"
                  >
                    <span className={clsx("h-2 w-2 shrink-0 rounded-[2px]", k.dot)} aria-hidden />
                    <span className="truncate">{r.title || "Untitled run"}</span>
                    {r.status === "error" && (
                      <span className="flex shrink-0 items-center gap-1 text-xs text-danger">
                        <TriangleAlert className="h-3 w-3" />
                        failed
                      </span>
                    )}
                  </Link>
                </td>
                <td className="hidden py-2 pr-3 text-muted sm:table-cell">{k.label}</td>
                <td className="tabular py-2 text-right text-body">{formatMs(r.duration_ms)}</td>
                <td className="tabular hidden py-2 pl-3 text-right text-muted sm:table-cell">
                  {formatWhen(r.at)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {runs.length > 5 && (
        <Button size="sm" variant="ghost" className="mt-2 -ml-2.5" onClick={() => setOpen((v) => !v)}>
          {open ? "Show fewer" : `Show all ${runs.length}`}
        </Button>
      )}
    </div>
  );
}

function KeysPanel({
  keys,
  onChanged,
  onError,
}: {
  keys: ApiKeyInfo[];
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const [label, setLabel] = useState("");
  const [creating, setCreating] = useState(false);
  const [newKey, setNewKey] = useState("");
  const [copied, setCopied] = useState(false);

  async function create(event: FormEvent) {
    event.preventDefault();
    setCreating(true);
    try {
      const created = await auth.createKey(label);
      setNewKey(created.api_key);
      setCopied(false);
      setLabel("");
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Could not create the key.");
    } finally {
      setCreating(false);
    }
  }

  async function copy() {
    await navigator.clipboard?.writeText(newKey);
    setCopied(true);
  }

  return (
    <Panel>
      <PanelTitle hint="For scripts and integrations. A key carries your identity and your limits, so treat it like a password.">
        API keys
      </PanelTitle>

      {/* Shown in place rather than in a dialog: it is the one moment the key
          exists in readable form, and it should sit where it was asked for. */}
      {newKey && (
        <div className="mb-4 rounded-lg bg-plate-2 p-3 animate-develop">
          <p className="text-sm font-medium text-strong">Copy your new key now</p>
          <p className="mt-0.5 text-xs text-muted">
            Only its hash is stored, so it is shown this once. A lost key is replaced, not recovered.
          </p>
          <div className="mt-2.5 flex gap-2">
            <Input readOnly value={newKey} onFocus={(e) => e.currentTarget.select()} className="h-9 font-mono text-xs" />
            <Button variant="primary" onClick={() => void copy()} className="shrink-0">
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <Button size="sm" variant="ghost" className="mt-2 -ml-2.5" onClick={() => setNewKey("")}>
            I've stored it
          </Button>
        </div>
      )}

      <form onSubmit={create} className="mb-4 flex gap-2">
        <label htmlFor="key-label" className="sr-only">
          What the key is for
        </label>
        <Input
          id="key-label"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          placeholder="What is this key for?"
          maxLength={64}
          className="h-9"
        />
        <Button type="submit" loading={creating} className="shrink-0">
          <Plus className="h-4 w-4" />
          Create key
        </Button>
      </form>

      {keys.length === 0 ? (
        <p className="text-sm text-muted">No keys yet. Create one to use the API outside this app.</p>
      ) : (
        <ul className="divide-y divide-line/10">
          {keys.map((key) => (
            <li key={key.id} className="flex items-center gap-3 py-2.5">
              <KeyRound className="h-4 w-4 shrink-0 text-muted" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm text-body">{key.label || "Untitled key"}</p>
                <p className="text-xs text-muted">
                  Created {formatDate(key.created_at)},{" "}
                  {key.last_used_at ? `last used ${formatDate(key.last_used_at)}` : "never used"}
                </p>
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={async () => {
                  await auth.revokeKey(key.id);
                  await onChanged();
                }}
                aria-label={`Revoke ${key.label || "untitled key"}`}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

/** Answer on your own provider account instead of this server's budget.
 *
 *  Self-loading rather than fed by the page: it is an independent feature, and
 *  a server too old to have the endpoint should cost this panel, not the page. */
function OwnModelPanel() {
  const [state, setState] = useState<LLMKeyState | null>(null);
  const [missing, setMissing] = useState(false);
  const [editing, setEditing] = useState(false);
  const [provider, setProvider] = useState("deepinfra");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function load() {
    try {
      const next = await llmKey.get();
      setState(next);
      if (next.key) {
        setProvider(next.key.provider);
        setModel(next.key.model);
        setBaseUrl(next.key.provider === "custom" ? next.key.base_url : "");
      }
    } catch {
      setMissing(true);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function run(name: string, fn: () => Promise<string | void>) {
    setBusy(name);
    setError("");
    setNotice("");
    try {
      const message = await fn();
      if (message) setNotice(message);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy("");
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    void run("save", async () => {
      const saved = await llmKey.save({
        provider,
        model,
        base_url: provider === "custom" ? baseUrl : null,
        api_key: apiKey || null,
      });
      setApiKey("");
      setEditing(false);
      return saved.test?.message ?? "Saved.";
    });
  }

  if (missing) return null;

  const chosen = state?.providers.find((p) => p.id === provider);
  const saved = state?.key ?? null;
  const showForm = !!state?.available && (editing || !saved);
  const usage = state?.usage;

  return (
    <Panel>
      <PanelTitle hint="Answer on your own provider account. Your questions stop drawing on this server's token budget; search, safety checks and reading documents still run here.">
        Your model key
      </PanelTitle>

      {state === null ? (
        <Skeleton className="h-16 w-full" />
      ) : !state.available ? (
        <p className="text-sm text-muted">{state.reason}</p>
      ) : (
        <div className="flex flex-col gap-4">
          {saved && (
            <div className="flex flex-wrap items-center gap-3">
              <Cpu className="h-4 w-4 shrink-0 text-muted" />
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-2 text-sm text-body">
                  <span className="font-medium text-strong">{saved.model}</span>
                  <span className="text-muted">
                    on {state.providers.find((p) => p.id === saved.provider)?.label ?? saved.provider}
                  </span>
                  {saved.enabled ? <Tag tone="positive">in use</Tag> : <Tag>off</Tag>}
                </p>
                <p className="text-xs text-muted">
                  Key ending {saved.key_hint},{" "}
                  {saved.last_used_at ? `last used ${formatDate(saved.last_used_at)}` : "not used yet"}
                </p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                <Button
                  size="sm"
                  variant="secondary"
                  loading={busy === "test"}
                  onClick={() => run("test", async () => (await llmKey.test()).message)}
                >
                  Test
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  loading={busy === "toggle"}
                  onClick={() =>
                    run("toggle", async () => {
                      await llmKey.toggle(!saved.enabled);
                      return saved.enabled
                        ? "Questions now use this server's models."
                        : "Questions now use your key.";
                    })
                  }
                >
                  {saved.enabled ? "Use server models" : "Use my key"}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setEditing((v) => !v)}>
                  {editing ? "Cancel" : "Change"}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  loading={busy === "remove"}
                  aria-label="Remove your model key"
                  onClick={() => run("remove", async () => (await llmKey.remove()).message)}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </div>
            </div>
          )}

          {saved?.last_error && <Alert tone="caution">Last problem: {saved.last_error}</Alert>}

          {saved && usage && (
            <p className="text-sm text-muted">
              This month on your key: {usage.month_questions.toLocaleString()} answer
              {usage.month_questions === 1 ? "" : "s"}, {compact(usage.month_input)} tokens in and{" "}
              {compact(usage.month_output)} out. Counts are estimated when your provider doesn't
              report them; your provider's dashboard has the exact bill.
            </p>
          )}

          {showForm && (
            <form onSubmit={save} className="grid gap-3 sm:grid-cols-2">
              <Field label="Provider" htmlFor="byok-provider" hint={chosen?.note || undefined}>
                <Select id="byok-provider" value={provider} onChange={(e) => setProvider(e.target.value)}>
                  {state.providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </Select>
              </Field>
              {provider === "custom" ? (
                <Field
                  label="Base URL"
                  htmlFor="byok-url"
                  hint="Must speak the OpenAI chat-completions API over https."
                >
                  <Input
                    id="byok-url"
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder="https://api.example.com/v1"
                    inputMode="url"
                    required
                  />
                </Field>
              ) : (
                <Field label="Endpoint" htmlFor="byok-endpoint">
                  <Input id="byok-endpoint" readOnly value={chosen?.base_url ?? ""} className="text-muted" />
                </Field>
              )}
              <Field
                label="Model"
                htmlFor="byok-model"
                hint="Exactly as your provider names it. It must support tool calling."
              >
                <Input
                  id="byok-model"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder={chosen?.example_model || "model id"}
                  maxLength={200}
                  required
                />
              </Field>
              <Field
                label="API key"
                htmlFor="byok-key"
                hint={
                  saved
                    ? "Leave empty to keep your saved key. Changing provider or URL asks for it again."
                    : "Stored encrypted. It is never shown again."
                }
              >
                <Input
                  id="byok-key"
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={512}
                  required={!saved}
                />
              </Field>
              <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
                <Button type="submit" variant="primary" loading={busy === "save"}>
                  Save and test
                </Button>
                <p className="text-xs text-muted">
                  A short test call runs first. A key that fails it isn't saved.
                </p>
              </div>
            </form>
          )}

          {error && <Alert>{error}</Alert>}
          {notice && <Alert tone="positive">{notice}</Alert>}

          <p className="text-xs text-muted">
            Claude, ChatGPT and Gemini subscriptions don't come with API keys. To use one of those
            with your documents, connect it under Connect AI apps below.
          </p>
        </div>
      )}
    </Panel>
  );
}

/** Your shelves as a tool in other AI apps, over MCP. An app signs in through
 *  the consent page and is listed here until it is disconnected. */
function ConnectedAppsPanel() {
  const [state, setState] = useState<ConnectionsState | null>(null);
  const [missing, setMissing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function load() {
    try {
      setState(await connectedApps.list());
    } catch {
      // MCP switched off on this server: the panel has nothing to offer.
      setMissing(true);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  if (missing) return null;
  if (!state) {
    return (
      <Panel>
        <Skeleton className="h-28 w-full" />
      </Panel>
    );
  }

  // Without a configured public address the server cannot name itself, but
  // this page knows where it is served from, and the API sits beside it.
  const url = state.mcp_url ?? `${window.location.origin}/api/mcp`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setError("Couldn't copy. Select the address and copy it yourself.");
    }
  }

  async function disconnect(id: string) {
    setBusy(id);
    setError("");
    try {
      await connectedApps.disconnect(id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy("");
    }
  }

  return (
    <Panel>
      <PanelTitle hint="Use your shelves from Claude, ChatGPT, Gemini, Claude Code or any app that speaks MCP. Answers come from your shelves, and questions count toward your usage.">
        Connect AI apps
      </PanelTitle>

      <div className="space-y-5">
        <div>
          <p className="mb-1.5 text-sm text-muted">Server address</p>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 truncate rounded-md border border-line/15 bg-plate-2 px-3 py-2 text-sm text-strong">
              {url}
            </code>
            <Button onClick={() => void copy()} className="shrink-0">
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
        </div>

        {!state.oauth && (
          <Alert tone="caution">
            Signing in from Claude, ChatGPT or Gemini isn't set up on this server yet. Apps that
            accept a header can still connect with one of your API keys.
          </Alert>
        )}

        <ul className="space-y-2 text-sm">
          {state.oauth && (
            <>
              <Step name="Claude">
                On claude.ai or in the desktop app, open Customize, then Connectors. Choose Add,
                then Add custom connector, and paste the address. If it asks how to sign in, choose
                Automatic registration. On Team and Enterprise plans an owner adds it first, under
                Organization settings.
              </Step>
              <Step name="ChatGPT">
                Open Plugins, choose +, then Add custom MCP server. Paste the address, choose
                OAuth, then Create as a plugin. Install it, then start a new chat and turn it on
                there. Business, Enterprise and Edu workspaces, on the web.
              </Step>
              <Step name="Gemini">
                On gemini.google.com, open Settings, then Connected Apps, and choose Add a custom
                app. Paste the address. Personal Google accounts in the US, with History on.
              </Step>
            </>
          )}
          <Step name="Claude Code">
            <code className="break-words text-strong">claude mcp add --transport http rag {url}</code>
            {state.oauth ? ", then run /mcp to sign in." : null}
          </Step>
          <Step name="Anything else">
            Send an API key as <code className="text-strong">Authorization: Bearer grk_…</code>
          </Step>
        </ul>

        {state.prompts && state.prompts.length > 0 && (
          <div>
            <p className="mb-1 text-sm font-medium text-strong">Study prompts</p>
            <p className="mb-2 text-sm text-muted">
              Ready-made requests that turn a shelf into study material. Pick one by name in the
              connected app; in Claude Code they are slash commands, such as{" "}
              <code className="text-strong">/mcp__rag__{state.prompts[0].name}</code>.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {state.prompts.map((p) => (
                <Tag key={p.name} tone="neutral">
                  {p.title}
                </Tag>
              ))}
            </div>
          </div>
        )}

        <div>
          <p className="mb-1 text-sm font-medium text-strong">Connected apps</p>
          {state.connections.length === 0 ? (
            <p className="text-sm text-muted">None yet. Apps you allow show up here.</p>
          ) : (
            <ul className="divide-y divide-line/10">
              {state.connections.map((app) => {
                const writes = app.scopes.includes("rag.write");
                return (
                  <li key={app.id} className="flex items-center gap-3 py-2.5">
                    <Plug className="h-4 w-4 shrink-0 text-muted" />
                    <div className="min-w-0 flex-1">
                      <p className="flex items-center gap-2 text-sm text-body">
                        <span className="truncate">{app.name || "Unnamed app"}</span>
                        <Tag tone={writes ? "caution" : "neutral"}>
                          {writes ? "Reads and adds" : "Reads only"}
                        </Tag>
                      </p>
                      <p className="truncate text-xs text-muted">
                        {app.redirect_hosts.join(", ") || "No return address"} ·{" "}
                        {app.last_used_at ? `last used ${formatWhen(app.last_used_at)}` : "not used yet"}
                      </p>
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      loading={busy === app.id}
                      onClick={() => void disconnect(app.id)}
                      aria-label={`Disconnect ${app.name || "this app"}`}
                    >
                      <Unplug className="h-4 w-4" />
                      Disconnect
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {error && <Alert>{error}</Alert>}
      </div>
    </Panel>
  );
}

/** Which shelves may also use the server's outside tools (web search and the
 * like). Not shown at all on a server that offers none, which is most. */
function OutsideToolsPanel() {
  const [list, setList] = useState<ShelfInfo[] | null>(null);
  const [servers, setServers] = useState<OutsideToolServer[]>([]);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    shelves.list().then(
      (data) => {
        setList(data.shelves);
        setServers(data.outside_tools ?? []);
      },
      () => setList([]),
    );
  }, []);

  // No skeleton while loading: on most servers this panel never appears, and
  // a placeholder that then vanishes reads as something broken.
  if (list === null || servers.length === 0) return null;

  async function toggle(shelf: ShelfInfo, on: boolean) {
    // The default shelf may have no row yet; the server makes one.
    const key = shelf.id ?? "default";
    setBusy(key);
    setError("");
    try {
      const updated = await shelves.update(key, { external_tools: on });
      // Matched by slug, which is unique per account: the default shelf's id
      // goes from null to real on its first change.
      setList((rows) =>
        rows ? rows.map((row) => (row.slug === shelf.slug ? { ...row, ...updated } : row)) : rows,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy("");
    }
  }

  return (
    <Panel>
      <PanelTitle hint="On for every shelf. The assistant searches only when your documents don't have the answer, and only for questions on the shelf's subject. Turn it off to keep a shelf to your documents alone.">
        Web search
      </PanelTitle>

      <div className="space-y-5">
        <ul className="space-y-2 text-sm">
          {servers.map((server) => (
            <li key={server.name} className="flex flex-col gap-0.5 sm:flex-row sm:gap-3">
              <span className="flex shrink-0 items-center gap-1.5 font-medium text-strong sm:w-28">
                <Globe className="h-3.5 w-3.5 text-muted" />
                {server.name}
              </span>
              <span className="flex min-w-0 flex-wrap items-center gap-2 text-muted">
                {server.description || server.tools.join(", ") || "No description"}
                {server.status !== "ok" && <Tag tone="caution">Unavailable right now</Tag>}
              </span>
            </li>
          ))}
        </ul>

        <p className="text-sm text-muted">
          When it searches, the search words the assistant writes go to these services. They come from
          your question and can include words from your documents, never whole files. Anything taken
          from the web is marked as such in the answer.
        </p>

        <ul className="divide-y divide-line/10">
          {list.map((shelf) => {
            const key = shelf.id ?? "default";
            const on = Boolean(shelf.external_tools);
            return (
              <li key={key} className="flex items-center gap-3 py-2.5">
                <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3">
                  <input
                    type="checkbox"
                    className="h-4 w-4 shrink-0 accent-[rgb(var(--star))]"
                    checked={on}
                    disabled={busy === key}
                    onChange={(e) => void toggle(shelf, e.target.checked)}
                  />
                  <span className="truncate text-sm text-body">{shelf.name}</span>
                </label>
                <Tag tone="neutral">{on ? "Documents and web" : "Documents only"}</Tag>
              </li>
            );
          })}
        </ul>

        {error && <Alert>{error}</Alert>}
      </div>
    </Panel>
  );
}

function Step({ name, children }: { name: string; children: ReactNode }) {
  return (
    <li className="flex flex-col gap-0.5 sm:flex-row sm:gap-3">
      <span className="shrink-0 font-medium text-strong sm:w-28">{name}</span>
      <span className="min-w-0 text-muted">{children}</span>
    </li>
  );
}

/** Change your own password. Succeeding signs every other device out. */
function PasswordPanel({ onChanged }: { onChanged: () => Promise<void> }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setDone("");
    if (next !== confirm) {
      setError("Those passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      const result = await auth.changePassword(current, next);
      setDone(result.message);
      setCurrent("");
      setNext("");
      setConfirm("");
      // The server rotated our session token; reload what was cached against
      // the old one.
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change your password.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel>
      <PanelTitle hint="Changing it signs you out everywhere else. This tab stays signed in.">
        Password
      </PanelTitle>
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-3">
        <Field label="Current password" htmlFor="pw-current">
          <Input
            id="pw-current"
            type="password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            autoComplete="current-password"
            required
          />
        </Field>
        <Field label="New password" htmlFor="pw-new">
          <Input
            id="pw-new"
            type="password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            autoComplete="new-password"
            required
          />
        </Field>
        <Field label="Confirm new password" htmlFor="pw-confirm">
          <Input
            id="pw-confirm"
            type="password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            autoComplete="new-password"
            required
          />
        </Field>
        <div className="space-y-3 sm:col-span-3">
          {error && <Alert>{error}</Alert>}
          {done && <Alert tone="positive">{done}</Alert>}
          <Button type="submit" loading={busy}>
            Change password
          </Button>
        </div>
      </form>
    </Panel>
  );
}

/** Signed-in devices: the answer to "is someone else in my account?", and the
 *  button that acts on it. */
function SessionsPanel({
  sessions,
  onChanged,
  onError,
}: {
  sessions: SessionInfo[] | null;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState("");

  async function run(id: string, fn: () => Promise<unknown>) {
    setBusy(id);
    try {
      await fn();
      await onChanged();
    } catch (err) {
      onError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy("");
    }
  }

  const others = (sessions ?? []).filter((s) => !s.current).length;

  return (
    <Panel>
      <PanelTitle
        action={
          others > 0 ? (
            <Button size="sm" variant="ghost" loading={busy === "all"} onClick={() => run("all", auth.revokeOtherSessions)}>
              Sign out the others
            </Button>
          ) : undefined
        }
      >
        Signed-in devices
      </PanelTitle>

      {sessions === null ? (
        <Skeleton className="h-16 w-full" />
      ) : sessions.length === 0 ? (
        <p className="text-sm text-muted">No active sessions. Sign in again to see this device listed.</p>
      ) : (
        <ul className="divide-y divide-line/10">
          {sessions.map((session) => (
            <li key={session.id} className="flex items-center gap-3 py-2.5">
              <Monitor className="h-4 w-4 shrink-0 text-muted" />
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-2 truncate text-sm text-body">
                  {describeAgent(session.user_agent)}
                  {session.current && <Tag tone="positive">this device</Tag>}
                </p>
                <p className="text-xs text-muted">
                  {session.ip ?? "Unknown address"}, last active{" "}
                  {session.last_seen_at ? formatDate(session.last_seen_at) : "never"}
                </p>
              </div>
              <Button
                size="sm"
                variant="ghost"
                loading={busy === session.id}
                onClick={() => run(session.id, () => auth.revokeSession(session.id))}
                aria-label="Sign this device out"
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

function compact(n: number): string {
  if (n < 10_000) return n.toLocaleString();
  return new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

/** A user-agent string is not something to show a person. This picks out the
 *  browser and platform, which is all that makes a session recognisable. */
function describeAgent(agent: string | null): string {
  if (!agent) return "Unknown device";
  const browser =
    /Edg\//.test(agent) ? "Edge"
    : /OPR\/|Opera/.test(agent) ? "Opera"
    : /Chrome\//.test(agent) ? "Chrome"
    : /Safari\//.test(agent) ? "Safari"
    : /Firefox\//.test(agent) ? "Firefox"
    : null;
  const platform =
    /Windows/.test(agent) ? "Windows"
    : /Android/.test(agent) ? "Android"
    : /iPhone|iPad|iOS/.test(agent) ? "iOS"
    : /Mac OS X|Macintosh/.test(agent) ? "macOS"
    : /Linux/.test(agent) ? "Linux"
    : null;
  if (browser && platform) return `${browser} on ${platform}`;
  if (browser || platform) return browser ?? platform ?? "";
  // Scripts and curl land here; the raw string is the only useful identifier.
  return agent.slice(0, 40);
}

function formatDate(value: string): string {
  if (!value) return "—";
  return new Date(value).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/** The month's budget as one bar, the same severity steps as the limit
 *  meters, so "close to the limit" looks the same wherever it appears. */
function MonthBar({ used, max }: { used: number; max: number }) {
  const share = Math.min(1, used / max);
  const tone = share >= 1 ? "bg-danger" : share >= 0.8 ? "bg-caution" : "bg-star";
  const track = share >= 1 ? "bg-danger/15" : share >= 0.8 ? "bg-caution/15" : "bg-star/[0.12]";
  return (
    <>
      <div className={clsx("mt-6 h-2 overflow-hidden rounded-full", track)} aria-hidden>
        <div
          className={clsx("h-full origin-left rounded-full transition-transform duration-700 ease-out", tone)}
          style={{ transform: `scaleX(${share})` }}
        />
      </div>
      <p className="mt-2 text-xs text-muted">Starts again on {resetDay()}.</p>
    </>
  );
}

/** The monthly window is the calendar month in UTC (limits/service.py keys it
 *  by "%Y%m"), so it starts again on the 1st. */
function resetDay(): string {
  const now = new Date();
  const next = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1));
  return next.toLocaleDateString(undefined, { day: "numeric", month: "long", timeZone: "UTC" });
}
