import clsx from "clsx";
import { Check, Copy, KeyRound, Monitor, Plus, Trash2, TriangleAlert } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import {
  auth,
  trace,
  type ApiKeyInfo,
  type LimitsInfo,
  type SessionInfo,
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
      </div>
    </div>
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
