// The diagram, drawn as a star-forming region.
//
// Every block is a star on its hand-placed position (lib/pipeline.ts), joined
// by filaments. Nothing is lit until the run reaches it: a block that starts
// working flares with diffraction spikes and the gas around it begins to glow
// in its emission line — OIII for the vector half, H-alpha for the graph, SII
// for exact terms. By the end of a run the gas shows where the work went, and
// each star's size shows how long it took.
//
// Hand-rolled SVG: the layout is fixed, so a graph library would only add
// weight. Colour comes from the theme tokens, so both exposures are one set of
// class names.

import clsx from "clsx";
import { useEffect, useRef, useState } from "react";

import type { PipelineGraph } from "../../api";
import { pulse } from "../../lib/nebula";
import {
  extent,
  formatMs,
  headline,
  LANE_LABELS,
  NODE_H,
  NODE_W,
  nodeChannel,
  place,
  type NodeRun,
  type NodeState,
  type PlacedNode,
} from "../../lib/pipeline";

const TEXT = { oiii: "text-oiii", halpha: "text-halpha", sii: "text-sii", star: "text-strong" } as const;

interface Props {
  graph: PipelineGraph;
  runs: Record<string, NodeRun>;
  selected: string | null;
  onSelect: (name: string) => void;
  /** Scale the drawing to its container instead of scrolling at 1:1. */
  fit?: boolean;
}

/** Where a block's star sits: the centre of its old box, nudged by a fixed
 *  per-name offset so the field reads as a sky rather than a grid. The nudge
 *  is small enough that parallel legs still read as parallel. */
function centre(node: PlacedNode): { x: number; y: number } {
  let h = 0;
  for (const c of node.name) h = (h * 31 + c.charCodeAt(0)) | 0;
  const jx = ((h & 0xff) / 255 - 0.5) * 22;
  const jy = (((h >> 8) & 0xff) / 255 - 0.5) * 14;
  return { x: node.pos.x + NODE_W / 2 + jx, y: node.pos.y + NODE_H / 2 + jy };
}

export function Diagram({ graph, runs, selected, onSelect, fit }: Props) {
  const nodes = place(graph);
  const { width, height: baseHeight } = extent(nodes);
  const lanes = LANE_LABELS[graph.pipeline] ?? [];

  // Fitted, the drawing shrinks with its frame; stars and labels are scaled
  // back up by the same factor (within reason) so they keep their size on
  // screen while the distances between them shrink.
  const drawing = useRef<SVGSVGElement>(null);
  const [textScale, setTextScale] = useState(1);
  useEffect(() => {
    if (!fit || !drawing.current) return;
    const el = drawing.current;
    const measure = () => {
      const shown = el.getBoundingClientRect().width || width;
      setTextScale(Math.min(1.9, Math.max(1, (width + 40) / shown)));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [fit, width]);

  // Rows spread apart by the same factor, so enlarged labels in parallel legs
  // keep the gap between them; only the distances along the run shrink.
  const sy = fit ? textScale : 1;
  const at = new Map(
    nodes.map((n) => {
      const c = centre(n);
      return [n.name, { x: c.x, y: c.y * sy }] as const;
    }),
  );
  const height = baseHeight * sy;
  const anyRun = Object.keys(runs).length > 0;

  // Ignite the page's nebula in this block's colour as it starts working.
  const seen = useRef(new Map<string, NodeState>());
  useEffect(() => {
    for (const [name, run] of Object.entries(runs)) {
      if (run.state === "running" && seen.current.get(name) !== "running") {
        pulse(nodeChannel(name), 0.7);
      }
      seen.current.set(name, run.state);
    }
  }, [runs]);

  return (
    // The wide diagram scrolls inside its own frame; the page never scrolls
    // sideways.
    <div
      className={clsx(
        "relative rounded-lg bg-void/70 ring-1 ring-inset ring-line/10",
        fit ? "overflow-x-auto" : "max-h-[72vh] overflow-auto",
      )}
    >
      <svg
        ref={drawing}
        viewBox={`-20 -48 ${width + 40} ${height + 84}`}
        // Both dimensions as attributes, 1:1 with the viewBox, so the frame
        // exactly bounds the drawing. Fitted, it scales with its container
        // down to a width where the labels still read, then scrolls.
        width={fit ? "100%" : width + 40}
        height={fit ? undefined : height + 84}
        // Narrower than this the labels would collide; a phone scrolls the
        // drawing sideways instead.
        className={fit ? "block h-auto min-w-[1000px] lg:min-w-[760px]" : undefined}
        style={fit ? undefined : { display: "block", maxWidth: "none" }}
        role="group"
        aria-label={`${graph.pipeline} pipeline: ${nodes.length} stages`}
      >
        <defs>
          {(["oiii", "halpha", "sii", "star"] as const).map((c) => (
            <radialGradient key={c} id={`gas-${c}`}>
              <stop offset="0%" stopColor={`rgb(var(--${c === "star" ? "star" : c}))`} stopOpacity={0.5} />
              <stop offset="45%" stopColor={`rgb(var(--${c === "star" ? "star" : c}))`} stopOpacity={0.16} />
              <stop offset="100%" stopColor={`rgb(var(--${c === "star" ? "star" : c}))`} stopOpacity={0} />
            </radialGradient>
          ))}
        </defs>

        {/* The gas: one soft cloud per block that has run, brighter where the
            work was longer. Screened together on the dark exposure, printed
            as density on the light plate. */}
        <g className="mix-blend-multiply dark:mix-blend-screen" aria-hidden>
          {nodes.map((node) => {
            const run = runs[node.name];
            if (!run || run.state === "skipped" || run.state === "idle") return null;
            const p = at.get(node.name)!;
            const channel = nodeChannel(node.name);
            const r = 70 + Math.min(70, Math.log10(run.totalMs + 1) * 22);
            return (
              <circle
                key={node.name}
                cx={p.x}
                cy={p.y}
                r={r}
                fill={`url(#gas-${channel})`}
                // Fades in once, when the run first reaches the block.
                className={clsx(
                  "animate-[fade_900ms_cubic-bezier(0.23,1,0.32,1)_both]",
                  channel === "star" ? "opacity-40" : "opacity-90",
                )}
              />
            );
          })}
        </g>

        {lanes.map((lane) => (
          <text key={lane.row} x={-8} y={lane.row * 92 * sy - 4} className="fill-muted" style={{ fontSize: 11 * textScale }}>
            {lane.label}
          </text>
        ))}

        {/* Filaments. Lit when the block they lead to has run; a filament
            into a block that is working right now carries travelling light. */}
        {graph.edges.map((edge) => {
          const a = at.get(edge.from);
          const b = at.get(edge.to);
          if (!a || !b) return null;
          const target = runs[edge.to];
          const lit = target && target.state !== "skipped";
          const live = target?.state === "running";
          const d = filament(a, b);
          return (
            <g key={`${edge.from}->${edge.to}`} aria-hidden>
              <path
                d={d}
                className={clsx(
                  "fill-none transition-[stroke-opacity] duration-500",
                  lit ? "stroke-strong" : "stroke-line",
                )}
                strokeOpacity={lit ? 0.42 : anyRun ? 0.12 : 0.22}
                strokeWidth={1}
              />
              {live && (
                <path
                  d={d}
                  className={clsx("motion-travel fill-none", TEXT[nodeChannel(edge.to)])}
                  stroke="currentColor"
                  strokeWidth={1.6}
                  strokeLinecap="round"
                  strokeDasharray="6 18"
                  style={{ animation: "filament 900ms linear infinite" }}
                />
              )}
            </g>
          );
        })}

        {nodes.map((node) => (
          <Star
            key={node.name}
            node={node}
            p={at.get(node.name)!}
            run={runs[node.name]}
            selected={selected === node.name}
            onSelect={onSelect}
            k={textScale}
          />
        ))}
      </svg>
    </div>
  );
}

function Star({
  node,
  p,
  run,
  selected,
  onSelect,
  k,
}: {
  node: PlacedNode;
  p: { x: number; y: number };
  run: NodeRun | undefined;
  selected: boolean;
  onSelect: (name: string) => void;
  /** Label and star scale, for a fitted drawing. */
  k: number;
}) {
  const state: NodeState = run?.state ?? "idle";
  const channel = nodeChannel(node.name);
  const count = run?.steps.length ?? 0;
  const readout = run ? headline(node.name, run) || formatMs(run.totalMs) : node.optional ? "optional" : "";
  const color = state === "error" ? "text-danger" : TEXT[channel];
  // Magnitude: a star's size is how much of the run's time it took.
  const r =
    state === "ok" || state === "error"
      ? 4 + Math.min(6, Math.log10((run?.totalMs ?? 0) + 1) * 1.8)
      : state === "running"
        ? 5.5
        : 3.5;

  return (
    <g
      transform={`translate(${p.x}, ${p.y}) scale(${k})`}
      onClick={() => onSelect(node.name)}
      className={clsx("group cursor-pointer outline-none", color)}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(node.name);
        }
      }}
      aria-label={`${node.label}: ${STATE_WORD[state]}${readout ? `, ${readout}` : ""}${count > 1 ? `, ran ${count} times` : ""}`}
    >
      {/* Hit area well past the star itself. */}
      <rect x={-56} y={-22} width={112} height={64} fill="transparent" />

      {/* Reticle: the selected star, framed as a telescope would frame it. */}
      <g
        className={clsx(
          "text-strong transition-[opacity,transform] duration-200 ease-out",
          selected ? "opacity-100" : "opacity-0 group-hover:opacity-40 group-focus-visible:opacity-100",
        )}
        aria-hidden
      >
        <circle r={17} fill="none" stroke="currentColor" strokeOpacity={0.55} strokeWidth={1} />
        {[0, 90, 180, 270].map((a) => (
          <line key={a} x1={20} x2={26} y1={0} y2={0} stroke="currentColor" strokeWidth={1} transform={`rotate(${a})`} />
        ))}
      </g>

      {/* Spikes while working: six long from the mirror, two faint from the
          struts. They scale in from just below full size, never from nothing. */}
      <g
        aria-hidden
        className={clsx(
          "pointer-events-none origin-center transition-[opacity,transform] duration-200 ease-out [transform-box:fill-box]",
          state === "running" ? "scale-100 animate-twinkle opacity-100" : "scale-90 opacity-0",
        )}
        stroke="currentColor"
        strokeLinecap="round"
      >
        {[90, 150, 210].map((a) => (
          <line key={a} x1={-17} x2={17} y1={0} y2={0} strokeWidth={0.9} strokeOpacity={0.85} transform={`rotate(${a})`} />
        ))}
        <line x1={-9} x2={9} y1={0} y2={0} strokeWidth={0.6} strokeOpacity={0.5} />
      </g>

      {/* Companions: a block that ran several times carries one point per
          call (up to six), so "once" and "nine times" differ at a glance. */}
      {count > 1 &&
        Array.from({ length: Math.min(count, 6) }, (_, i) => {
          const a = (i / Math.min(count, 6)) * Math.PI * 2 - Math.PI / 2;
          return <circle key={i} cx={Math.cos(a) * 11} cy={Math.sin(a) * 11} r={1.3} fill="currentColor" opacity={0.7} />;
        })}

      <circle
        r={r}
        className="transition-[r] duration-500 ease-out"
        fill={state === "idle" || state === "skipped" ? "rgb(var(--void))" : "currentColor"}
        stroke="currentColor"
        strokeOpacity={state === "idle" ? 0.45 : state === "skipped" ? 0.3 : 1}
        strokeDasharray={state === "skipped" ? "2 2" : undefined}
        strokeWidth={1}
      />

      <text
        y={26}
        textAnchor="middle"
        className={clsx(
          "text-[12px] font-medium transition-colors duration-200",
          state === "idle" || state === "skipped" ? "fill-muted" : state === "error" ? "fill-danger" : "fill-strong",
        )}
      >
        {node.label}
      </text>
      {readout && (
        <text y={40} textAnchor="middle" className="fill-muted text-[10.5px] [font-variant-numeric:tabular-nums]">
          {readout}
          {count > 1 ? `, ×${count}` : ""}
        </text>
      )}
    </g>
  );
}

const STATE_WORD: Record<NodeState, string> = {
  idle: "not reached",
  running: "working",
  ok: "done",
  error: "failed",
  skipped: "skipped",
};

/** A gently bowed filament between two stars. Edges that run backwards (the
 *  review loop, rerank back to the agent) arc over the top instead, clear of
 *  the parallel legs and the stars between. */
function filament(a: { x: number; y: number }, b: { x: number; y: number }): string {
  if (b.x < a.x - 4) {
    const lift = Math.min(a.y, b.y) - 165;
    return `M ${a.x} ${a.y} C ${a.x} ${lift}, ${b.x} ${lift}, ${b.x} ${b.y}`;
  }
  const mx = (a.x + b.x) / 2;
  const bow = (b.y - a.y) * 0.15;
  return `M ${a.x} ${a.y} C ${mx} ${a.y + bow}, ${mx} ${b.y - bow}, ${b.x} ${b.y}`;
}
