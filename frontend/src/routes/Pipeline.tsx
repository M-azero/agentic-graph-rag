// The pipeline inspector: ask a question, watch the stars light up, select one
// to see what it actually received and returned.
//
// Three pipelines share this page. Query and review stream from
// `/trace/query`. An ingest runs in the background (often in another process),
// so it is opened by job id — and if it is still running, followed live from
// its event stream.

import clsx from "clsx";
import { Play, RotateCcw, Square } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  ApiError,
  followIngest,
  trace as traceApi,
  traceQuery,
  type PipelineGraph,
  type TraceAnswer,
  type TraceRunSummary,
  type TraceStep,
} from "../api";
import { fileName } from "../components/chat/Sources";
import { Diagram } from "../components/pipeline/Diagram";
import { StepInspector } from "../components/pipeline/StepInspector";
import { Timeline } from "../components/pipeline/Timeline";
import { Alert, Button, Input, PanelTitle, Select, Skeleton } from "../components/ui";
import { useAuth } from "../lib/auth";
import { formatMs, runStateByNode } from "../lib/pipeline";

const TITLES: Record<string, string> = {
  query: "Answering",
  ingest: "Reading a document",
  review: "Review loop",
};

const BLURBS: Record<string, string> = {
  query:
    "One question, from the guard that screens it to the tokens it costs. Each stage lights up as the run reaches it; select one to see exactly what it received and returned.",
  ingest:
    "A document becoming searchable passages and a knowledge graph. Add a file in Chat and open its run here, live while it is being read.",
  review:
    "Research, check, repair. Runs when the review loop is switched on; otherwise questions are answered directly.",
};

export default function Pipeline() {
  const { me } = useAuth();
  const [graphs, setGraphs] = useState<PipelineGraph[] | null>(null);
  const [pipeline, setPipeline] = useState("query");
  const [question, setQuestion] = useState("");
  const [preset, setPreset] = useState("general");
  const [steps, setSteps] = useState<TraceStep[]>([]);
  const [answer, setAnswer] = useState<TraceAnswer | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [runs, setRuns] = useState<TraceRunSummary[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [following, setFollowing] = useState(false);
  const [error, setError] = useState("");
  const abortRef = useRef<AbortController | null>(null);

  const graph = graphs?.find((g) => g.pipeline === pipeline) ?? null;
  const presets = me?.presets ?? [];

  // A step is re-sent while it runs, so the latest copy of each id wins.
  const upsert = useCallback((step: TraceStep) => {
    setSteps((prev) => {
      const at = prev.findIndex((s) => s.id === step.id);
      if (at === -1) return [...prev, step];
      const next = prev.slice();
      next[at] = step;
      return next;
    });
  }, []);

  useEffect(() => {
    traceApi
      .pipelines()
      .then((d) => setGraphs(d.pipelines))
      .catch((e) => {
        setGraphs([]);
        setError(
          e instanceof ApiError && e.status === 404
            ? "Tracing is switched off on this server, so there is nothing to inspect."
            : "Could not load the pipeline diagram.",
        );
      });
  }, []);

  const loadRuns = useCallback(() => {
    traceApi
      .runs()
      .then((d) => setRuns(d.runs))
      .catch(() => undefined); // a convenience, not the page
  }, []);

  useEffect(loadRuns, [loadRuns]);
  useEffect(() => () => abortRef.current?.abort(), []);

  const nodeRuns = useMemo(() => runStateByNode(steps), [steps]);
  const selectedNode = graph?.nodes.find((n) => n.name === selected) ?? null;

  function reset() {
    abortRef.current?.abort();
    abortRef.current = null;
    setSteps([]);
    setAnswer(null);
    setError("");
    setFollowing(false);
  }

  async function run() {
    if (!question.trim() || busy) return;
    reset();
    setBusy(true);
    setCurrent(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await traceQuery(
        { question: question.trim(), preset },
        {
          onStep: upsert,
          onAnswer: (a) => {
            setAnswer(a);
            setCurrent(a.trace_id);
          },
        },
        controller.signal,
      );
      loadRuns();
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "The run failed.");
    } finally {
      setBusy(false);
      if (abortRef.current === controller) abortRef.current = null;
    }
  }

  const open = useCallback(
    async (id: string) => {
      reset();
      setCurrent(id);
      try {
        const record = await traceApi.read(id);
        setPipeline(record.pipeline);
        setSteps(record.steps);
        // Still being read: follow it, so the diagram lights up as it goes.
        if (record.pipeline === "ingest" && record.status === "running") {
          const controller = new AbortController();
          abortRef.current = controller;
          setFollowing(true);
          try {
            await followIngest(id, { onStatus: () => undefined, onStep: upsert }, controller.signal);
            const settled = await traceApi.read(id);
            setSteps(settled.steps);
            loadRuns();
          } catch {
            /* aborted, or the stream was refused: what was read stays shown */
          } finally {
            if (abortRef.current === controller) {
              abortRef.current = null;
              setFollowing(false);
            }
          }
        }
      } catch {
        setError("That run has expired or is no longer available.");
      }
    },
    // reset, upsert and loadRuns only touch state setters and refs, so the
    // first render's copies are as good as any later one's.
    [],
  );

  // Deep link from Chat or the account page: `/pipeline?run=<id>`.
  const [params] = useSearchParams();
  const runParam = params.get("run");
  useEffect(() => {
    if (runParam) void open(runParam);
  }, [runParam, open]);

  const live = busy || following;

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex max-w-[1400px] flex-col gap-4 px-1 pb-10 pt-4 sm:px-4">
        <header className="flex flex-wrap items-end justify-between gap-4 px-1">
          <div className="max-w-2xl">
            <h1 className="display flex items-center gap-3 text-3xl">
              Pipeline
              {live && (
                <span className="flex items-center gap-1.5 text-sm font-normal text-muted [font-stretch:100%]" role="status">
                  <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" />
                  live
                </span>
              )}
            </h1>
            <p className="mt-2 text-body">{BLURBS[pipeline]}</p>
          </div>
          {graphs && graphs.length > 0 && (
            <div className="flex rounded-full bg-line/[0.07] p-0.5" role="tablist" aria-label="Pipeline">
              {graphs.map((g) => (
                <button
                  key={g.pipeline}
                  type="button"
                  role="tab"
                  aria-selected={pipeline === g.pipeline}
                  onClick={() => {
                    setPipeline(g.pipeline);
                    setSelected(null);
                  }}
                  className={clsx(
                    "rounded-full px-3.5 py-1.5 text-sm font-medium transition-colors duration-150",
                    pipeline === g.pipeline ? "bg-plate text-strong shadow-panel" : "text-muted hover:text-strong",
                  )}
                >
                  {TITLES[g.pipeline] ?? g.pipeline}
                </button>
              ))}
            </div>
          )}
        </header>

        {error && <Alert>{error}</Alert>}

        {pipeline !== "ingest" && (
          <form
            className="plate flex flex-wrap items-center gap-2 p-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run();
            }}
          >
            <label htmlFor="trace-q" className="sr-only">
              Question to trace
            </label>
            {/* The fields are full width by design; the wrappers set their share
                of the row. */}
            <div className="min-w-[16rem] flex-1">
              <Input
                id="trace-q"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="Ask something your documents cover, and watch it run"
                className="border-transparent bg-transparent hover:border-transparent"
                disabled={busy}
              />
            </div>
            <div className="w-40 shrink-0">
              <Select value={preset} onChange={(e) => setPreset(e.target.value)} aria-label="Mode" disabled={busy}>
                {presets.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </Select>
            </div>
            {busy ? (
              <Button type="button" onClick={() => abortRef.current?.abort()}>
                <Square className="h-3 w-3 fill-current" />
                Stop
              </Button>
            ) : (
              <Button type="submit" variant="primary" disabled={!question.trim()}>
                <Play className="h-3.5 w-3.5 fill-current" />
                Run
              </Button>
            )}
          </form>
        )}
        {/* A traced run is real: say so rather than let the page read as a
            free simulator. */}
        {pipeline !== "ingest" && (
          <p className="-mt-2 px-1 text-xs text-muted">
            A traced run calls the same models and counts against the same limits as asking in
            Chat.
          </p>
        )}

        {graphs === null ? (
          <Skeleton className="h-80 w-full" />
        ) : graph ? (
          <div
            className={clsx(
              "grid items-start gap-4",
              selectedNode && "xl:grid-cols-[minmax(0,1fr)_400px]",
            )}
          >
            <section className="plate flex min-w-0 flex-col gap-3 p-3" aria-label="Diagram">
              <Diagram graph={graph} runs={nodeRuns} selected={selected} onSelect={setSelected} fit />
              <Legend />
            </section>
            {selectedNode && (
              <div className="xl:sticky xl:top-2 xl:max-h-[calc(100vh-6rem)] xl:overflow-y-auto">
                <StepInspector
                  key={selectedNode.name}
                  node={selectedNode}
                  run={nodeRuns[selectedNode.name]}
                  onClose={() => setSelected(null)}
                />
              </div>
            )}
          </div>
        ) : null}

        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
          <div className="flex min-w-0 flex-col gap-4">
            {answer && <AnswerPanel answer={answer} />}
            <Timeline steps={steps} selected={selected} onSelect={setSelected} />
          </div>
          <RunList runs={runs} current={current} onOpen={(id) => void open(id)} onRefresh={loadRuns} />
        </div>
      </div>
    </div>
  );
}

function Legend() {
  const items = [
    { dot: "bg-oiii", label: "Meaning (vectors)" },
    { dot: "bg-halpha", label: "Connections (graph)" },
    { dot: "bg-sii", label: "Exact terms" },
    { dot: "bg-strong", label: "Joining and judging" },
  ];
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 px-1 text-xs text-muted">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5">
          <span className={clsx("h-2 w-2 rounded-full", i.dot)} />
          {i.label}
        </span>
      ))}
      <span className="ml-auto">A star's size is how long it worked. Select one for its data.</span>
    </div>
  );
}

const OUTCOME: Record<string, string> = {
  ok: "Answered",
  flagged: "Answered, flagged by the guard",
  refused: "Not covered by your documents",
  off_topic: "Off topic",
  blocked: "Withheld by the guard",
  redacted: "Answered, sensitive details removed",
};

function AnswerPanel({ answer }: { answer: TraceAnswer }) {
  return (
    <section className="plate p-5 animate-develop">
      <PanelTitle hint={OUTCOME[answer.outcome] ?? answer.outcome}>Answer</PanelTitle>
      <p className="max-w-[68ch] whitespace-pre-wrap text-body">{answer.answer}</p>
      {answer.safety && (
        <p className="mt-3 text-sm text-muted">
          Guard: {answer.safety.action} at the {answer.safety.stage}
          {answer.safety.reasons.length > 0 && `, because ${answer.safety.reasons.join(", ")}`}.
        </p>
      )}
      {answer.sources.length > 0 && (
        <ul className="mt-3 flex flex-wrap gap-1.5">
          {[...new Set(answer.sources.map((s) => fileName(s.source)))].map((name) => (
            <li key={name} className="rounded-full bg-line/[0.07] px-2 py-0.5 text-xs text-body">
              {name}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function RunList({
  runs,
  current,
  onOpen,
  onRefresh,
}: {
  runs: TraceRunSummary[];
  current: string | null;
  onOpen: (id: string) => void;
  onRefresh: () => void;
}) {
  // Eight is a screen's worth; the open run stays listed even when older.
  const [all, setAll] = useState(false);
  const head = runs.slice(0, 8);
  const shown =
    all || !current || head.some((r) => r.trace_id === current)
      ? all ? runs : head
      : [...head, ...runs.filter((r) => r.trace_id === current)];
  return (
    <section className="plate p-5">
      <PanelTitle
        action={
          <Button size="sm" variant="ghost" onClick={onRefresh} aria-label="Refresh recent runs">
            <RotateCcw className="h-3.5 w-3.5" />
          </Button>
        }
      >
        Recent runs
      </PanelTitle>
      {runs.length === 0 ? (
        <p className="text-sm text-muted">
          No runs yet. Ask a question above, or <Link to="/chat" className="text-strong underline decoration-line/30">add a document in Chat</Link>.
        </p>
      ) : (
        <>
        <ul className="-mx-2 flex flex-col">
          {shown.map((r) => (
            <li key={r.trace_id}>
              <button
                type="button"
                onClick={() => onOpen(r.trace_id)}
                aria-current={current === r.trace_id ? "true" : undefined}
                className={clsx(
                  "flex w-full flex-col rounded-md px-2 py-2 text-left transition-colors",
                  current === r.trace_id ? "bg-line/[0.08]" : "hover:bg-line/[0.04]",
                )}
              >
                <span className="flex w-full items-center gap-2">
                  <span
                    className={clsx(
                      "h-1.5 w-1.5 shrink-0 rounded-full",
                      r.pipeline === "ingest" ? "bg-halpha" : "bg-oiii",
                    )}
                    aria-hidden
                  />
                  <span className="min-w-0 flex-1 truncate text-sm text-body">
                    {r.title || "Untitled run"}
                  </span>
                </span>
                <span className="tabular pl-3.5 text-xs text-muted">
                  {TITLES[r.pipeline] ?? r.pipeline}, {r.steps} steps, {formatMs(r.duration_ms)}
                  {r.status === "error" && <span className="text-danger">, failed</span>}
                  {r.status === "running" && ", still running"}
                </span>
              </button>
            </li>
          ))}
        </ul>
        {runs.length > 8 && (
          <button
            type="button"
            onClick={() => setAll((v) => !v)}
            className="mt-2 text-sm text-muted underline decoration-line/30 underline-offset-[3px] transition-colors hover:text-strong"
          >
            {all ? "Show fewer" : `Show all ${runs.length} runs`}
          </button>
        )}
        </>
      )}
    </section>
  );
}
