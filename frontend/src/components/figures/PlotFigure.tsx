import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { axisTicks, smoothPath, textWidth, type Point } from "../../lib/drawing";
import type { Plot, Series } from "../../lib/figures";
import { Words } from "./Drawing";

// Ink only, so that a graph prints the way it looks: lines are told apart by
// their dashes, points by their shape and bars by their fill.
//
// There are no values on hover, on purpose: reading them off the axes is part
// of the question.

const WIDEST = 500;
const DASHES = ["", "8 5", "2.5 4", "12 4 2.5 4"];
const FILLS = [0.85, 0.3, 0.55, 0.12];

export function PlotFigure({ plot }: { plot: Plot }) {
  const [box, width] = useWidth();
  const names = [...new Set(plot.series.flatMap((s) => (s.form === "bars" ? s.points.map((p) => p.name ?? "") : [])))];
  // A bar stands at its name's place on the axis.
  const series = plot.series.map((s) =>
    s.form === "bars" ? { ...s, points: s.points.map((p) => ({ ...p, x: names.indexOf(p.name ?? "") })) } : s,
  );
  const all = series.flatMap((s) => s.points);
  const exact = series.every((s) => s.form === "line") && all.length <= 8;
  const plain = Math.round(Math.min(300, Math.max(210, width * 0.56)));

  // The number on each bar stands up where the bars are too thin for it.
  const bars = series.filter((s) => s.form === "bars");
  const widest = Math.max(0, ...bars.flatMap((s) => s.points.map((p) => textWidth(number(p.y), 12))));
  const standing = widest > (0.68 * (width - 60)) / Math.max(1, names.length * bars.length) + 4;

  const top = standing ? 34 + widest : 30;
  const yTicks = axisTicks(all.map((p) => p.y), exact, plain - 72, names.length > 0);
  const left = 10 + Math.max(18, ...yTicks.map((t) => textWidth(number(t), 12)));
  const right = width - 16;
  const slot = (right - left) / Math.max(1, names.length);
  const turned = names.some((n) => textWidth(n, 12) > slot - 6);
  const foot = turned ? 34 + 0.6 * Math.max(...names.map((n) => textWidth(n, 12))) : 42;
  // Labels that stand or lean get room of their own, not the graph's.
  const height = plain + (top - 30) + (foot - 42);
  const bottom = height - foot;

  const xTicks = names.length > 0 ? [] : axisTicks(all.map((p) => p.x), exact, right - left);
  const scale = (ticks: number[], from: number, to: number) => (v: number) =>
    from + ((v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0] || 1)) * (to - from);
  const toX = names.length > 0 ? (v: number) => left + (v + 0.5) * slot : scale(xTicks, left, right);
  const toY = scale(yTicks, bottom, top);
  const at = (p: Point): Point => ({ x: toX(p.x), y: toY(p.y) });
  const inside = (ticks: number[]) => ticks.length > 0 && ticks[0] <= 0 && ticks[ticks.length - 1] >= 0;
  const baseline = inside(yTicks) ? toY(0) : bottom;
  const upright = inside(xTicks) ? toX(0) : left;

  const thick = Math.min(30, (slot * 0.68) / Math.max(1, bars.length));
  // Points on a curve, both without a name, are one thing drawn twice.
  const legend = series.some((s) => s.label || alike(series, s).length > 1);

  return (
    <div className="figure" ref={box}>
      {plot.title && <p className="mb-1 text-center text-sm font-medium text-strong">{plot.title}</p>}
      <svg
        width={width}
        height={height}
        role="img"
        aria-label={describe(plot)}
        className="mx-auto block max-w-full text-strong"
        fill="none"
        stroke="currentColor"
        fontSize={12}
        data-tabular
      >
        <g strokeOpacity={0.14}>
          {xTicks.map((t) => (
            <path key={t} d={`M${toX(t)},${top} V${bottom}`} />
          ))}
          {yTicks.map((t) => (
            <path key={t} d={`M${left},${toY(t)} H${right}`} />
          ))}
        </g>
        <path d={`M${upright},${top - 4} V${bottom} M${left},${baseline} H${right}`} strokeOpacity={0.65} strokeWidth={1.2} />

        {bars.map((s, k) =>
          s.points.map((p, i) => {
            const x = toX(p.x) + (k - bars.length / 2) * thick + 1;
            const y = toY(p.y);
            return (
              <g key={`${k}:${i}`}>
                <path
                  d={bar(x, thick - 2, baseline, y)}
                  fill="currentColor"
                  fillOpacity={FILLS[k % FILLS.length]}
                  strokeWidth={1}
                />
                {standing ? (
                  <g transform={`translate(${x + thick / 2 + 3} ${y + (p.y < 0 ? 5 : -5)}) rotate(-90)`}>
                    <Words x={0} y={0} anchor={p.y < 0 ? "end" : "start"}>
                      {number(p.y)}
                    </Words>
                  </g>
                ) : (
                  <Words x={x + thick / 2 - 1} y={p.y < 0 ? y + 14 : y - 5} anchor="middle">
                    {number(p.y)}
                  </Words>
                )}
              </g>
            );
          }),
        )}
        {series.map((s, i) =>
          s.form === "bars" ? null : s.form === "points" ? (
            s.points.map((p, k) => <Marker key={`${i}:${k}`} {...at(p)} shape={markerOf(series, s)} />)
          ) : (
            <path
              key={i}
              d={
                s.form === "curve"
                  ? smoothPath(s.points.map(at))
                  : s.points.map((p, k) => `${k === 0 ? "M" : "L"}${at(p).x},${at(p).y}`).join(" ")
              }
              strokeWidth={2}
              strokeLinejoin="round"
              strokeDasharray={DASHES[lineOf(series, s)]}
            />
          ),
        )}

        {xTicks.map((t) => (
          <Words key={t} x={toX(t)} y={bottom + 17} anchor="middle" quiet>
            {/\byears?\b/i.test(plot.x) ? t : number(t)}
          </Words>
        ))}
        {names.map((n, i) =>
          turned ? (
            <g key={n} transform={`translate(${toX(i) + 4} ${bottom + 14}) rotate(-36)`}>
              <Words x={0} y={0} anchor="end" quiet>
                {n}
              </Words>
            </g>
          ) : (
            <Words key={n} x={toX(i)} y={bottom + 17} anchor="middle" quiet>
              {n}
            </Words>
          ),
        )}
        {yTicks.map((t) => (
          <Words key={t} x={left - 7} y={toY(t) + 4} anchor="end" quiet>
            {number(t)}
          </Words>
        ))}
        <Words x={0} y={13}>
          {plot.y}
        </Words>
        <Words x={(left + right) / 2} y={height - 4} anchor="middle">
          {plot.x}
        </Words>
      </svg>
      {legend && (
        <div className="mt-2 flex flex-wrap justify-center gap-x-5 gap-y-1 text-sm text-body" aria-hidden>
          {series.map((s, i) => (
            <span key={i} className="flex items-center gap-2">
              <Key>
                {s.form === "bars" ? (
                  <path
                    d="M6,2 H22 V12 H6 Z"
                    fill="currentColor"
                    fillOpacity={FILLS[bars.indexOf(s) % FILLS.length]}
                    strokeWidth={1}
                  />
                ) : s.form === "points" ? (
                  <Marker x={14} y={7} shape={markerOf(series, s)} />
                ) : (
                  <path d="M0,7 H28" strokeWidth={2} strokeDasharray={DASHES[lineOf(series, s)]} />
                )}
              </Key>
              {s.label || unnamed(series, s)}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/** The room there is, so the writing keeps its size on a phone. */
function useWidth() {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(WIDEST);
  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return;
    const read = () => {
      const style = getComputedStyle(element);
      const room = element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      if (room > 0) setWidth(Math.round(Math.min(WIDEST, Math.max(250, room))));
    };
    read();
    const watch = new ResizeObserver(read);
    watch.observe(element);
    return () => watch.disconnect();
  }, []);
  return [box, width] as const;
}

const drawnAs = (s: Series) => (s.form === "bars" ? "Bars" : s.form === "points" ? "Points" : "Line");
const alike = (series: Series[], s: Series) => series.filter((o) => drawnAs(o) === drawnAs(s));
const lineOf = (series: Series[], s: Series) => alike(series, s).indexOf(s) % DASHES.length;
const markerOf = (series: Series[], s: Series) => alike(series, s).indexOf(s) % 4;
const unnamed = (series: Series[], s: Series) =>
  alike(series, s).length > 1 ? `${drawnAs(s)} ${alike(series, s).indexOf(s) + 1}` : drawnAs(s);

function Marker({ x, y, shape }: Point & { shape: number }) {
  const fill = shape % 2 === 0 ? "currentColor" : "rgb(var(--plate))";
  return shape < 2 ? (
    <circle cx={x} cy={y} r={4} fill={fill} strokeWidth={1.5} />
  ) : (
    <path d={`M${x},${y - 5} l5,5 l-5,5 l-5,-5 Z`} fill={fill} strokeWidth={1.5} />
  );
}

function Key({ children }: { children: ReactNode }) {
  return (
    <svg width={28} height={14} fill="none" stroke="currentColor" className="shrink-0 text-strong">
      {children}
    </svg>
  );
}

/** A bar with its free end rounded. */
function bar(x: number, width: number, from: number, to: number): string {
  const r = Math.min(3, Math.abs(to - from));
  const d = to < from ? r : -r;
  return (
    `M${x},${from} V${to + d} Q${x},${to} ${x + r},${to} H${x + width - r} ` +
    `Q${x + width},${to} ${x + width},${to + d} V${from} Z`
  );
}

/** "12,000", "−0.5" */
function number(v: number): string {
  return v.toLocaleString("en", { maximumSignificantDigits: 6 }).replace("-", "−");
}

function describe(plot: Plot): string {
  const series = plot.series.map((s) => {
    const points = s.points
      .slice(0, 24)
      .map((p) => (p.name !== undefined ? `${p.name} ${number(p.y)}` : `(${number(p.x)}, ${number(p.y)})`));
    return `${s.label || s.form}: ${points.join(", ")}`;
  });
  return `Graph${plot.title ? `, ${plot.title}` : ""}. ${plot.y} against ${plot.x}. ${series.join(". ")}.`;
}
