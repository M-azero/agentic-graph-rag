// The pipeline inspector: a run, drawn as a star cluster that fills the page.
//
// The question sits at the centre; every stage it passed through, every call
// the agent made, every search under those calls and every passage a search
// returned radiate outward on their own rings, lighting up as the run reaches
// them. The plates float over the sky: the dock (replay and the question) at
// the bottom, recent runs from the left, a star's detail from the right.
//
// Three pipelines share this page. Query and review stream from
// `/trace/query`. An ingest runs in the background (often in another process),
// so it is opened by job id — and if it is still running, followed live from
// its event stream.

import clsx from "clsx";
import { History, Play, RotateCcw, Square, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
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
import { BranchToggle, PassageDetail, RootDetail } from "../components/pipeline/Detail";
import { Scrubber } from "../components/pipeline/Scrubber";
import { Sky } from "../components/pipeline/Sky";
import { StepInspector } from "../components/pipeline/StepInspector";
import { Alert, Button, Input, PanelTitle, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { formatMs, type NodeState } from "../lib/pipeline";
import { buildTree, defaultCollapsed, foldable, ROOT, type RunTree, type SkyNode } from "../lib/runtree";

const TITLES: Record<string, string> = {
  query: "Answering",
  ingest: "Reading a document",
  review: "Review loop",
};

const BLURBS: Record<string, string> = {
  query:
    "Your question sits at the centre. Every stage it passes through lights up on the rings around it, down to the passages each search found.",
  ingest:
    "A document becoming searchable passages and a knowledge graph. Add a file in Chat, then open its run here, live while it is being read.",
  review:
    "Research, check, repair. Runs when the review loop is switched on; otherwise questions are answered directly.",
};

const OUTCOME: Record<string, string> = {
  ok: "Answered",
  flagged: "Answered, flagged by the guard",
  refused: "Not covered by your documents",
  off_topic: "Off topic",
  blocked: "Withheld by the guard",
  redacted: "Answered, sensitive details removed",
};

function useSize(ref: RefObject<HTMLElement>): { w: number; h: number } {
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setSize({ w: el.offsetWidth, h: el.offsetHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return size;
}

/** Keep a closing plate on screen long enough to leave the way it came. */
function usePresence<T>(value: T | null, ms: number): [T | null, boolean] {
  const [kept, setKept] = useState<T | null>(value);
  useEffect(() => {
    if (value !== null) {
      setKept(value);
      return;
    }
    const id = window.setTimeout(() => setKept(null), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return [value ?? kept, value === null && kept !== null];
}

export default function Pipeline() {
  const { me } = useAuth();
  const [graphs, setGraphs] = useState<PipelineGraph[] | null>(null);
  const [pipeline, setPipeline] = useState("query");
  const [question, setQuestion] = useState("");
  const [preset, setPreset] = useState("general");
  const [steps, setSteps] = useState<TraceStep[]>([]);
  const [title, setTitle] = useState("");
  const [answer, setAnswer] = useState<TraceAnswer | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [runs, setRuns] = useState<TraceRunSummary[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [following, setFollowing] = useState(false);
  const [error, setError] = useState("");
  const [runKey, setRunKey] = useState(0);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [t, setT] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [runsOpen, setRunsOpen] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const graph = graphs?.find((g) => g.pipeline === pipeline) ?? null;
  const presets = me?.presets ?? [];
  const live = busy || following;

  const tree = useMemo(() => buildTree(graph, steps, title, pipeline), [graph, steps, title, pipeline]);

  // A run that returned a great many passages opens with its searches folded,
  // once; after that the folding is the reader's.
  const foldedFor = useRef(-1);
  useEffect(() => {
    if (foldedFor.current === runKey || tree.template) return;
    const fold = defaultCollapsed(tree);
    if (fold.size) {
      foldedFor.current = runKey;
      setCollapsed(fold);
    }
  }, [tree, runKey]);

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
            : "Could not load the pipeline.",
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

  function reset() {
    abortRef.current?.abort();
    abortRef.current = null;
    setSteps([]);
    setAnswer(null);
    setError("");
    setFollowing(false);
    setSelected(null);
    setCollapsed(new Set());
    setPlaying(false);
    setT(null);
    setRunKey((k) => k + 1);
  }

  async function run() {
    if (!question.trim() || busy) return;
    reset();
    setTitle(question.trim());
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
      setRunsOpen(false);
      try {
        const record = await traceApi.read(id);
        setPipeline(record.pipeline);
        setTitle(record.title);
        setSteps(record.steps);
        // Still being read: follow it, so the sky lights up as it goes.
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
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  // Deep link from Chat or the account page: `/pipeline?run=<id>`.
  const [params] = useSearchParams();
  const runParam = params.get("run");
  useEffect(() => {
    if (runParam) void open(runParam);
  }, [runParam, open]);

  // Arriving while documents are being read: show the one in progress, live,
  // rather than an empty sky — and when it settles, the next one, since
  // uploads are read one at a time. Only while nothing else was asked for: a
  // deep link or a run the reader picked always wins. Seen in production: five
  // uploads, a visit here, and the only run opened had already finished.
  const autoRun = useRef<string | null>(null);
  useEffect(() => {
    if (runParam || live) return;
    if (current && current !== autoRun.current) return;
    const running = runs.find(
      (r) => r.pipeline === "ingest" && r.status === "running" && r.trace_id !== current,
    );
    if (!running) return;
    autoRun.current = running.trace_id;
    void open(running.trace_id);
  }, [runs, runParam, live, current, open]);

  // The next document starts a moment after the last one settles, so while
  // following uploads keep the run list fresh enough to catch it. Bounded:
  // a few seconds of looking, not a poll for as long as the page is open.
  useEffect(() => {
    if (!autoRun.current || live || current !== autoRun.current) return;
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (tries > 5) clearInterval(timer);
      loadRuns();
    }, 2000);
    return () => clearInterval(timer);
  }, [live, current, loadRuns]);

  function switchPipeline(next: string) {
    if (next === pipeline || live) return;
    reset();
    setTitle("");
    setCurrent(null);
    setPipeline(next);
  }

  // -- replay ----------------------------------------------------------------------

  const tRef = useRef(t);
  tRef.current = t;
  useEffect(() => {
    if (!playing) return;
    const D = tree.duration;
    if (D <= 0) {
      setPlaying(false);
      return;
    }
    // Short runs replay at their own pace; long ones are compressed to a few
    // seconds, so the shape of the run reads as one gesture.
    const rate = D / Math.min(9000, Math.max(4000, D));
    let cur = tRef.current === null || tRef.current >= D ? 0 : tRef.current;
    let last = performance.now();
    let raf = 0;
    setT(cur);
    const tick = (now: number) => {
      cur += (now - last) * rate;
      last = now;
      if (cur >= D) {
        setT(null);
        setPlaying(false);
        return;
      }
      setT(cur);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // A replay runs over the run it started on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing]);

  // -- folding ---------------------------------------------------------------------

  const toggle = useCallback((id: string, openIt?: boolean) => {
    setCollapsed((prev) => {
      const folded = prev.has(id);
      const want = openIt ?? folded;
      if (want !== folded) return prev;
      const next = new Set(prev);
      if (want) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);
  const openAll = useCallback(() => setCollapsed(new Set()), []);
  const foldAll = useCallback(() => {
    setCollapsed(foldable(tree, 1));
    setSelected((s) => (s && (tree.nodes.get(s)?.depth ?? 0) > 1 ? null : s));
  }, [tree]);

  // -- layout of the plates ----------------------------------------------------------

  const frame = useRef<HTMLDivElement>(null);
  const top = useRef<HTMLDivElement>(null);
  const dock = useRef<HTMLDivElement>(null);
  const sheet = useRef<HTMLDivElement>(null);
  const { w } = useSize(frame);
  const sheetSize = useSize(sheet);
  const phone = w > 0 && w < 640;
  const topSize = useSize(top);
  const dockSize = useSize(dock);
  const wide = w >= 1100;

  const selectedNode = selected ? tree.nodes.get(selected) : undefined;
  const [panelNode, leaving] = usePresence(selectedNode ?? null, 200);
  const [drawer, drawerLeaving] = usePresence(runsOpen ? true : null, 200);

  const insets = useMemo(
    () => ({
      top: (top.current?.offsetTop ?? 64) + topSize.h + 16,
      // On a phone the detail rises over the dock, so the sky keeps what is
      // above it; wider, the detail takes the right edge.
      bottom: (selectedNode && phone ? Math.max(dockSize.h, sheetSize.h) : dockSize.h) + 28,
      right: selectedNode && !phone ? 424 : 0,
      left: runsOpen && wide ? 352 : 0,
    }),
    [topSize.h, dockSize.h, sheetSize.h, selectedNode, phone, runsOpen, wide],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (selected) setSelected(null);
      else if (runsOpen) setRunsOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selected, runsOpen]);

  const kind = TITLES[pipeline] ?? pipeline;

  return (
    // The sky bleeds to the window's edges, under the app's own header, so the
    // cluster reads as the page rather than a picture on it.
    <div
      ref={frame}
      className="absolute -bottom-2 -left-2 -right-2 -top-16 overflow-hidden sm:-bottom-3 sm:-left-3 sm:-right-3 sm:-top-[68px]"
    >
      <Sky
        tree={tree}
        collapsed={collapsed}
        onToggle={toggle}
        onOpenAll={openAll}
        onFoldAll={foldAll}
        selected={selected}
        onSelect={setSelected}
        t={t}
        live={live}
        resetKey={`${pipeline}:${runKey}`}
        insets={insets}
        label={tree.template ? `${kind} pipeline, waiting for a run` : `${kind}: ${tree.nodes.get(ROOT)!.label}`}
      >
        {/* Title, pipeline and recent runs: top left, over the sky. */}
        <div
          ref={top}
          className="pointer-events-none absolute left-3 right-3 top-[64px] z-10 flex flex-wrap items-center gap-x-4 gap-y-2 sm:left-5 sm:right-5 sm:top-[72px]"
        >
          <h1 className="display flex items-center gap-3 text-2xl">
            Pipeline
            {live && (
              <span className="flex items-center gap-1.5 text-sm font-normal text-muted [font-stretch:100%]" role="status">
                <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" />
                live
              </span>
            )}
          </h1>
          {graphs && graphs.length > 0 && (
            <div
              className="pointer-events-auto flex rounded-full bg-plate p-0.5 shadow-panel ring-1 ring-inset ring-line/10"
              role="tablist"
              aria-label="Pipeline"
            >
              {graphs.map((g) => (
                <button
                  key={g.pipeline}
                  type="button"
                  role="tab"
                  aria-selected={pipeline === g.pipeline}
                  disabled={live && pipeline !== g.pipeline}
                  onClick={() => switchPipeline(g.pipeline)}
                  className={clsx(
                    "rounded-full px-3.5 py-1.5 text-sm font-medium transition-colors duration-150 disabled:opacity-40",
                    pipeline === g.pipeline ? "bg-line/[0.1] text-strong" : "text-muted hover:text-strong",
                  )}
                >
                  {TITLES[g.pipeline] ?? g.pipeline}
                </button>
              ))}
            </div>
          )}
          <button
            type="button"
            onClick={() => setRunsOpen((v) => !v)}
            aria-expanded={runsOpen}
            className="pointer-events-auto flex h-9 items-center gap-2 rounded-full bg-plate px-3.5 text-sm font-medium text-body shadow-panel ring-1 ring-inset ring-line/10 transition-[color,transform] duration-150 hover:text-strong active:scale-[0.97]"
          >
            <History className="h-4 w-4" />
            Recent runs
          </button>
          <Legend />
        </div>

        {/* Recent runs, from the left. */}
        {drawer && (
          <div
            className={clsx(
              "absolute bottom-3 left-3 top-[64px] z-20 w-[min(340px,calc(100%-24px))] overflow-y-auto sm:top-[68px]",
              drawerLeaving ? "pointer-events-none animate-slide-out-left" : "animate-slide-in-left",
            )}
          >
            <RunList
              runs={runs}
              current={current}
              onOpen={(id) => void open(id)}
              onRefresh={loadRuns}
              onClose={() => setRunsOpen(false)}
            />
          </div>
        )}

        {/* A star's detail: from the right, or rising as a sheet on a phone. */}
        {panelNode && (
          <div
            ref={sheet}
            className={clsx(
              "absolute inset-x-3 bottom-3 z-20 max-h-[52%] overflow-y-auto overscroll-contain sm:left-auto sm:top-[68px] sm:max-h-none sm:w-[410px]",
              // Only the plate takes the pointer; the sky below it stays draggable.
              "pointer-events-none",
              leaving ? "animate-sheet-out sm:animate-slide-out-right" : "[&>*]:pointer-events-auto",
            )}
          >
            <NodeDetail
              key={panelNode.id}
              node={panelNode}
              tree={tree}
              title={title}
              kind={kind}
              answer={answer}
              folded={collapsed.has(panelNode.id)}
              onToggle={(openIt) => toggle(panelNode.id, openIt)}
              onSelect={setSelected}
              onClose={() => setSelected(null)}
            />
          </div>
        )}

        {/* The dock: replay above the question. */}
        <div
          className="pointer-events-none absolute inset-x-3 bottom-3 z-10 flex justify-center transition-transform duration-300 ease-drawer"
          style={{ transform: `translateX(${selectedNode && wide ? -212 : 0}px)` }}
        >
          <div ref={dock} className="plate pointer-events-auto flex w-full max-w-[680px] flex-col gap-2.5 p-2.5 shadow-lift">
            {error && <Alert>{error}</Alert>}

            {tree.template ? (
              <p className="px-1.5 pt-0.5 text-sm text-body">{BLURBS[pipeline]}</p>
            ) : (
              <div className="flex flex-col gap-1.5 px-0.5">
                <Scrubber
                  tree={tree}
                  t={t}
                  live={live}
                  playing={playing}
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                  onScrub={(v) => {
                    setPlaying(false);
                    setT(v);
                  }}
                />
                {answer && (
                  <p className="flex items-center gap-2 px-1 text-sm text-muted">
                    {OUTCOME[answer.outcome] ?? answer.outcome}.
                    <button
                      type="button"
                      onClick={() => setSelected(ROOT)}
                      className="font-medium text-strong underline decoration-line/30 underline-offset-[3px] transition-colors hover:decoration-line/70"
                    >
                      Read the answer
                    </button>
                  </p>
                )}
              </div>
            )}

            {pipeline !== "ingest" ? (
              <>
                <form
                  className="flex items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run();
                  }}
                >
                  <label htmlFor="trace-q" className="sr-only">
                    Question to trace
                  </label>
                  {/* The fields are full width by design; the wrappers set
                      their share of the row. */}
                  <div className="min-w-0 flex-1">
                    <Input
                      id="trace-q"
                      value={question}
                      onChange={(e) => setQuestion(e.target.value)}
                      placeholder="Ask something your documents cover"
                      disabled={busy}
                    />
                  </div>
                  <div className="hidden w-36 shrink-0 sm:block">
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
                {/* A traced run is real: say so rather than let the page read
                    as a free simulator. */}
                <p className="px-1.5 text-xs text-muted">
                  A traced run calls the same models and counts against the same limits as asking in Chat.
                </p>
              </>
            ) : (
              tree.template && (
                <div className="flex flex-wrap items-center gap-2 px-0.5">
                  <Button size="sm" onClick={() => setRunsOpen(true)}>
                    <History className="h-3.5 w-3.5" />
                    Open a document's run
                  </Button>
                  <Link
                    to="/chat"
                    className="px-1 text-sm text-muted underline decoration-line/30 underline-offset-[3px] hover:text-strong"
                  >
                    Add a file in Chat
                  </Link>
                </div>
              )
            )}
          </div>
        </div>
      </Sky>
    </div>
  );
}

function NodeDetail({
  node,
  tree,
  title,
  kind,
  answer,
  folded,
  onToggle,
  onSelect,
  onClose,
}: {
  node: SkyNode;
  tree: RunTree;
  title: string;
  kind: string;
  answer: TraceAnswer | null;
  folded: boolean;
  onToggle: (open: boolean) => void;
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  if (node.kind === "root") {
    return <RootDetail tree={tree} title={title} kind={kind} answer={answer} onClose={onClose} />;
  }
  if (node.kind === "passage") {
    return <PassageDetail tree={tree} node={node} onClose={onClose} onSelect={onSelect} />;
  }
  const spec = {
    name: node.name,
    label: node.label,
    kind: node.spec?.kind ?? node.step?.kind ?? "",
    source: node.spec?.source ?? "",
    summary: node.spec?.summary ?? "",
    repeats: node.spec?.repeats ?? false,
    optional: node.spec?.optional ?? false,
  };
  const run = node.step
    ? { state: node.step.status as NodeState, steps: [node.step], totalMs: node.step.duration_ms ?? 0 }
    : undefined;
  return (
    <StepInspector node={spec} run={run} onClose={onClose}>
      <BranchToggle node={node} folded={folded} onToggle={onToggle} />
    </StepInspector>
  );
}

function Legend() {
  const items = [
    { dot: "bg-oiii", label: "Meaning" },
    { dot: "bg-halpha", label: "Connections" },
    { dot: "bg-sii", label: "Exact terms" },
    { dot: "bg-strong", label: "Joining and judging" },
  ];
  return (
    <div className="ml-auto hidden items-center gap-x-4 rounded-full bg-plate px-3.5 py-2 text-xs text-muted shadow-panel ring-1 ring-inset ring-line/10 xl:flex">
      {items.map((i) => (
        <span key={i.label} className="flex items-center gap-1.5">
          <span className={clsx("h-2 w-2 rounded-full", i.dot)} />
          {i.label}
        </span>
      ))}
    </div>
  );
}

function RunList({
  runs,
  current,
  onOpen,
  onRefresh,
  onClose,
}: {
  runs: TraceRunSummary[];
  current: string | null;
  onOpen: (id: string) => void;
  onRefresh: () => void;
  onClose: () => void;
}) {
  // Eight is a screen's worth; the open run stays listed even when older.
  const [all, setAll] = useState(false);
  const head = runs.slice(0, 8);
  const shown =
    all || !current || head.some((r) => r.trace_id === current)
      ? all
        ? runs
        : head
      : [...head, ...runs.filter((r) => r.trace_id === current)];
  return (
    <section className="plate p-5 shadow-lift" aria-label="Recent runs">
      <PanelTitle
        action={
          <span className="flex items-center gap-0.5">
            <Button size="sm" variant="ghost" onClick={onRefresh} aria-label="Refresh recent runs">
              <RotateCcw className="h-3.5 w-3.5" />
            </Button>
            <Button size="sm" variant="ghost" onClick={onClose} aria-label="Close recent runs">
              <X className="h-4 w-4" />
            </Button>
          </span>
        }
      >
        Recent runs
      </PanelTitle>
      {runs.length === 0 ? (
        <p className="text-sm text-muted">
          No runs yet. Ask a question below, or{" "}
          <Link to="/chat" className="text-strong underline decoration-line/30">
            add a document in Chat
          </Link>
          .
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
                      className={clsx("h-1.5 w-1.5 shrink-0 rounded-full", r.pipeline === "ingest" ? "bg-halpha" : "bg-oiii")}
                      aria-hidden
                    />
                    <span className="min-w-0 flex-1 truncate text-sm text-body">{r.title || "Untitled run"}</span>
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
