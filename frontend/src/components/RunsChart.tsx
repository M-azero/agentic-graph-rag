// Recent runs as columns: how long each one took, oldest on the left.
//
// One axis (seconds), one column per run, coloured by what kind of run it was
// — questions in OIII, documents read in H-alpha, the same lines they shine in
// everywhere else. The palette was run through the dataviz validator in both
// themes. Hover or focus a column for its details; the table beside the chart
// carries every value, so nothing here is colour- or pointer-only.

import clsx from "clsx";
import { TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

import type { TraceRunSummary } from "../api";
import { formatMs } from "../lib/pipeline";

export const KIND: Record<string, { label: string; fill: string; dot: string }> = {
  query: { label: "Questions", fill: "fill-oiii", dot: "bg-oiii" },
  ingest: { label: "Documents read", fill: "fill-halpha", dot: "bg-halpha" },
  other: { label: "Other runs", fill: "fill-sii", dot: "bg-sii" },
};

export const kindOf = (pipeline: string) => (pipeline in KIND ? pipeline : "other");

const H = 180;
const PAD_TOP = 12;
const PAD_LEFT = 40;
const BAR_MAX = 24;

function niceStep(max: number): number {
  const raw = max / 4;
  const pow = 10 ** Math.floor(Math.log10(raw || 1));
  const n = raw / pow;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * pow;
}

function tick(ms: number): string {
  if (ms === 0) return "0";
  return ms >= 1000 ? `${+(ms / 1000).toFixed(1)}s` : `${ms}ms`;
}

export function RunsChart({ runs }: { runs: TraceRunSummary[] }) {
  const navigate = useNavigate();
  const wrap = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState<number | null>(null);
  // Drawn in real pixels, so the 24px column cap and the 4px corners are what
  // they say rather than stretched with the container.
  const [W, setW] = useState(640);
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setW(Math.max(240, Math.round(entry.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const data = useMemo(() => [...runs].sort((a, b) => a.at - b.at), [runs]);
  const kinds = useMemo(() => [...new Set(data.map((r) => kindOf(r.pipeline)))], [data]);

  const max = Math.max(1, ...data.map((r) => r.duration_ms ?? 0));
  const step = niceStep(max);
  const top = Math.ceil(max / step) * step;
  const ticks = Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);

  const slot = (W - PAD_LEFT) / Math.max(data.length, 1);
  const y = (ms: number) => PAD_TOP + (1 - ms / top) * (H - PAD_TOP);

  const hovered = active !== null ? data[active] : null;

  return (
    <figure>
      {kinds.length > 1 && (
        <ul className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-body" aria-label="Legend">
          {kinds.map((k) => (
            <li key={k} className="flex items-center gap-1.5">
              <span className={clsx("h-2 w-2 rounded-[2px]", KIND[k].dot)} />
              {KIND[k].label}
            </li>
          ))}
        </ul>
      )}

      <div ref={wrap} className="relative" onMouseLeave={() => setActive(null)}>
        <svg
          viewBox={`0 0 ${W} ${H + 4}`}
          width={W}
          height={H + 4}
          className="block overflow-visible"
          role="img"
          aria-label={`Time taken by your last ${data.length} runs, oldest first. The table below lists every value.`}
        >
          {ticks.map((t) => (
            <line
              key={t}
              x1={PAD_LEFT}
              x2={W}
              y1={y(t)}
              y2={y(t)}
              className="stroke-line/10"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
          ))}
          {data.map((r, i) => {
            const cx = PAD_LEFT + slot * (i + 0.5);
            const w = Math.min(BAR_MAX, slot * 0.62);
            const top = y(r.duration_ms ?? 0);
            const h = Math.max(1.5, H - top);
            const rad = Math.min(4, w / 2, h);
            const x0 = cx - w / 2;
            return (
              <g key={r.trace_id}>
                <path
                  d={`M ${x0} ${H} V ${H - h + rad} Q ${x0} ${H - h} ${x0 + rad} ${H - h} H ${x0 + w - rad} Q ${x0 + w} ${H - h} ${x0 + w} ${H - h + rad} V ${H} Z`}
                  className={clsx(
                    KIND[kindOf(r.pipeline)].fill,
                    "transition-opacity duration-150",
                    active !== null && active !== i && "opacity-40",
                  )}
                />
                {/* The hit target is the whole slot, not the thin column. */}
                <rect
                  x={PAD_LEFT + slot * i}
                  y={0}
                  width={slot}
                  height={H}
                  fill="transparent"
                  tabIndex={0}
                  role="button"
                  aria-label={`${KIND[kindOf(r.pipeline)].label}: ${r.title || "untitled"}, ${formatMs(r.duration_ms)}${r.status === "error" ? ", failed" : ""}. Open in the inspector.`}
                  className="cursor-pointer outline-none"
                  onMouseEnter={() => setActive(i)}
                  onFocus={() => setActive(i)}
                  onBlur={() => setActive(null)}
                  onClick={() => navigate(`/pipeline?run=${encodeURIComponent(r.trace_id)}`)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      navigate(`/pipeline?run=${encodeURIComponent(r.trace_id)}`);
                    }
                  }}
                />
              </g>
            );
          })}
          <line x1={PAD_LEFT} x2={W} y1={H} y2={H} className="stroke-line/25" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        </svg>

        {/* Tick labels as HTML so they stay crisp while the plot stretches. */}
        {ticks.map((t) => (
          <span
            key={t}
            className="tabular pointer-events-none absolute left-0 w-8 -translate-y-1/2 text-right text-2xs text-muted"
            style={{ top: `${(y(t) / (H + 4)) * 100}%` }}
          >
            {tick(t)}
          </span>
        ))}

        {hovered && active !== null && (
          <div
            role="status"
            className="pointer-events-none absolute z-10 w-56 -translate-x-1/2 rounded-md border border-line/15 bg-plate px-3 py-2 text-xs shadow-lift"
            style={{
              left: `clamp(7rem, ${((PAD_LEFT + slot * (active + 0.5)) / W) * 100}%, calc(100% - 7rem))`,
              bottom: `calc(${((H - y(hovered.duration_ms ?? 0)) / (H + 4)) * 100}% + 10px)`,
            }}
          >
            <p className="flex items-center gap-1.5 text-muted">
              <span className={clsx("h-2 w-2 rounded-[2px]", KIND[kindOf(hovered.pipeline)].dot)} />
              {KIND[kindOf(hovered.pipeline)].label}
              <span className="ml-auto">{formatWhen(hovered.at)}</span>
            </p>
            <p className="mt-1 line-clamp-2 font-medium text-strong">{hovered.title || "Untitled run"}</p>
            <p className="tabular mt-1 text-body">
              {formatMs(hovered.duration_ms)}, {hovered.steps} steps
            </p>
            {hovered.status === "error" && (
              <p className="mt-1 flex items-center gap-1 text-danger">
                <TriangleAlert className="h-3 w-3" /> Failed
              </p>
            )}
          </div>
        )}
      </div>
    </figure>
  );
}

export function formatWhen(at: number): string {
  const d = new Date(at * 1000);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay
    ? d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
