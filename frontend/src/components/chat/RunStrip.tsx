// The run strip: the path one question took, lit as it is walked.
//
// A filament of stars, one per station. A station that is working right now
// is the only thing with diffraction spikes; one that finished settles to a
// steady point with its readout; one the run never needed stays a faint ring.
// The three search legs fan out between the agent and fusion, each in its own
// emission colour, and their strands meet again at Fuse.
//
// Driven entirely by `step` events — nothing here is simulated.

import clsx from "clsx";
import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";

import type { TraceStep } from "../../api";
import { pulse, type Channel } from "../../lib/nebula";
import { formatMs, type NodeState } from "../../lib/pipeline";
import { STOPPED, spanOf, stations, tokensOf, type Station } from "../../lib/run";
import { StarMark } from "../ui";

const LEGS = new Set(["vector", "graph", "keyword"]);

const TEXT: Record<Channel, string> = {
  oiii: "text-oiii",
  halpha: "text-halpha",
  sii: "text-sii",
  star: "text-strong",
};

const STATE_WORD: Record<NodeState, string> = {
  idle: "waiting",
  running: "working",
  ok: "done",
  error: "failed",
  skipped: "not needed",
};

const stateWord = (s: Station) => (s.readout === STOPPED ? STOPPED : STATE_WORD[s.state]);

export function RunStrip({
  steps,
  finished,
  traceId,
  tool,
  command,
  preview,
}: {
  steps: TraceStep[];
  finished: boolean;
  traceId?: string | null;
  /** Drawn before anything has run, to show the path an answer takes. */
  preview?: boolean;
  /** The tool the agent chose most recently, for the agent's readout. */
  tool?: string;
  /** The "/" command it answers: some take another path. */
  command?: string;
}) {
  const all = stations(steps, finished, command);
  const legs = all.filter((s) => LEGS.has(s.id));
  // Some runs search nothing: then there is no fan to draw.
  const fan = legs.length ? all.indexOf(legs[0]) : all.length;
  const before = all.slice(0, fan);
  const after = all.slice(fan + legs.length);
  const spine = legs.length ? [...before, null, ...after] : before;

  // Ignite the gas behind the page when a station starts working.
  const seen = useRef(new Map<string, NodeState>());
  useEffect(() => {
    for (const s of all) {
      const was = seen.current.get(s.id);
      if (s.state === "running" && was !== "running") pulse(s.channel, LEGS.has(s.id) ? 0.7 : 0.5);
      seen.current.set(s.id, s.state);
    }
  });

  const tokens = tokensOf(steps);
  const span = spanOf(steps);
  // Counted as drawn: the three searches are one stage on the strip.
  const done = (s: Station) => s.state === "ok" || s.state === "error";
  const ran = [...before, ...after].filter(done).length + (legs.some(done) ? 1 : 0);

  return (
    <figure className="select-none" aria-label={preview ? "The stages every answer goes through" : "How this answer was built"}>
      <ol
        className="relative grid items-start"
        style={{ gridTemplateColumns: `repeat(${spine.length}, minmax(0, 1fr))` }}
      >
        <Filament stations={spine} />
        {spine.map((s) =>
          s === null ? (
            <li key="legs" className="relative flex flex-col items-center">
              <div className="flex h-12 flex-col items-center justify-center gap-[3px]">
                {legs.map((leg) => (
                  <LegStar key={leg.id} station={leg} />
                ))}
              </div>
              <span
                className={clsx(
                  "mt-1 text-2xs transition-colors duration-200",
                  legs.some((l) => l.state === "running" || l.state === "ok") ? "text-strong" : "text-muted",
                  onPhone(legs.some((l) => l.state === "running")),
                )}
              >
                Search
              </span>
              <span className="tabular text-2xs text-muted/80 max-sm:hidden">{legsReadout(legs)}</span>
            </li>
          ) : (
            <StationStar
              key={s.id}
              station={s}
              readout={
                s.id === "agent" && s.readout !== STOPPED ? humanTool(tool || s.readout) : s.readout
              }
            />
          ),
        )}
      </ol>
      {/* Stopped in its first stage, a run has nothing to report. */}
      {!preview && (!finished || ran > 0) && (
      <figcaption className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span className="tabular">
          {finished ? `${ran} ${ran === 1 ? "stage" : "stages"}` : "Working"}, {formatMs(span)}
          {tokens !== null && `, ${tokens.toLocaleString()} tokens`}
        </span>
        {traceId && finished && (
          <Link
            to={`/pipeline?run=${encodeURIComponent(traceId)}`}
            className="text-body underline decoration-line/30 underline-offset-[3px] hover:text-strong hover:decoration-star"
          >
            Inspect this run
          </Link>
        )}
      </figcaption>
      )}
    </figure>
  );
}

/** On a phone eight labels cannot share the width, so only the stage that is
 *  working is named (it may spill over its idle neighbours); the rest stay for
 *  screen readers. Readouts are left to the caption and the inspector. */
function onPhone(working: boolean): string {
  return working ? "max-sm:max-w-none max-sm:overflow-visible whitespace-nowrap" : "max-sm:sr-only";
}

function StationStar({ station, readout }: { station: Station; readout: string }) {
  return (
    <li className="relative flex min-w-0 flex-col items-center" title={station.about}>
      <div className="flex h-12 items-center justify-center">
        <Star state={station.state} channel={station.channel} size="lg" />
      </div>
      <span
        className={clsx(
          "mt-1 max-w-full truncate text-2xs transition-colors duration-200",
          onPhone(station.state === "running"),
          station.state === "running" || station.state === "ok"
            ? "text-strong"
            : station.state === "error"
              ? "text-danger"
              : "text-muted",
        )}
      >
        {station.label}
      </span>
      <span className="tabular h-4 max-w-full truncate text-2xs text-muted/80 max-sm:hidden">
        {station.state === "running" ? "" : readout}
      </span>
      <span className="sr-only">
        {stateWord(station)}
        {station.ms > 0 && `, ${formatMs(station.ms)}`}
      </span>
    </li>
  );
}

function LegStar({ station }: { station: Station }) {
  return (
    <span className="flex h-[13px] items-center" title={`${station.label}: ${station.about}`}>
      <Star state={station.state} channel={station.channel} size="sm" />
      <span className="sr-only">
        {station.label}: {stateWord(station)}
        {station.readout && station.readout !== STOPPED && `, ${station.readout}`}
      </span>
    </span>
  );
}

/** One star in its current state. Spikes only while working. */
export function Star({
  state,
  channel,
  size,
}: {
  state: NodeState;
  channel: Channel;
  size: "sm" | "lg";
}) {
  const color = state === "error" ? "text-danger" : TEXT[channel];
  const box = size === "lg" ? "h-7 w-7" : "h-[13px] w-[13px]";
  const point = size === "lg" ? "h-2 w-2" : "h-[5px] w-[5px]";

  return (
    <span className={clsx("relative flex items-center justify-center", box, color)}>
      {/* The flare: spikes scale in from just below full size, never from
          nothing, and fade back out when the station settles. */}
      <StarMark
        core={false}
        className={clsx(
          "absolute inset-0 h-full w-full transition-[opacity,transform] duration-200 ease-out",
          state === "running" ? "scale-100 opacity-100 animate-twinkle" : "scale-90 opacity-0",
        )}
      />
      <span
        className={clsx(
          "rounded-full transition-[background-color,box-shadow,opacity] duration-300 ease-out",
          point,
          state === "idle" && "border border-current bg-transparent opacity-30",
          state === "skipped" && "border border-dashed border-current bg-transparent opacity-30",
          (state === "ok" || state === "running" || state === "error") && "bg-current",
        )}
      />
    </span>
  );
}

/** The thread the stars sit on. Lit up to the furthest station reached; the
 *  search section splits into three strands in the legs' own colours. */
function Filament({ stations }: { stations: (Station | null)[] }) {
  const n = stations.length;
  const reached = stations.reduce(
    (acc, s, i) => (s === null || s.state === "idle" ? acc : i),
    -1,
  );
  const legsAt = stations.indexOf(null);
  const x = (i: number) => ((i + 0.5) / n) * 100;
  const litTo = reached < 0 ? 0 : x(reached);

  return (
    <svg
      className="pointer-events-none absolute inset-x-0 top-0 h-12 w-full overflow-visible"
      viewBox="0 0 100 48"
      preserveAspectRatio="none"
      aria-hidden
    >
      <line x1={x(0)} y1={24} x2={x(n - 1)} y2={24} className="stroke-line/15" strokeWidth={1} vectorEffect="non-scaling-stroke" />
      <line
        x1={x(0)}
        y1={24}
        x2={Math.max(x(0), litTo)}
        y2={24}
        className="stroke-strong/45"
        strokeWidth={1}
        vectorEffect="non-scaling-stroke"
      />
      {legsAt >= 0 &&
        [
          { y: 8, cls: "stroke-oiii" },
          { y: 24, cls: "stroke-halpha" },
          { y: 40, cls: "stroke-sii" },
        ].map(({ y, cls }) => (
          <path
            key={cls}
            d={`M ${x(legsAt - 1)} 24 C ${x(legsAt - 0.5)} 24, ${x(legsAt - 0.5)} ${y}, ${x(legsAt)} ${y} S ${x(legsAt + 0.5)} 24, ${x(legsAt + 1)} 24`}
            className={clsx(cls, "fill-none transition-opacity duration-500")}
            strokeOpacity={reached >= legsAt ? 0.55 : 0.14}
            strokeWidth={1}
            vectorEffect="non-scaling-stroke"
          />
        ))}
    </svg>
  );
}

function legsReadout(legs: Station[]): string {
  const hits = legs
    .map((l) => /(\d+) hits/.exec(l.readout)?.[1])
    .filter(Boolean)
    .map(Number);
  return hits.length ? `${hits.reduce((a, b) => a + b, 0)} hits` : "";
}

const TOOL_WORDS: Record<string, string> = {
  hybrid_search: "all three",
  vector_search: "by meaning",
  graph_neighbors: "neighbours",
  expand_subgraph: "subgraph",
  get_entity: "entity",
  fulltext_search: "exact terms",
  compare: "compare",
  global_search: "whole shelf",
  read_around: "reading on",
};

function humanTool(tool: string): string {
  if (!tool) return "";
  return TOOL_WORDS[tool] ?? tool.replace(/_/g, " ");
}
