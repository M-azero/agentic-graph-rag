// Replay: the run's clock as a strip you can play or drag.
//
// Each step is a short bar at the time it ran, in its emission colour, on one
// of three lanes (stages, the agent's calls, the searches under them), so the
// strip is also the timeline: where the time went, at a glance. Moving the
// playhead sets the whole sky to that moment.

import clsx from "clsx";
import { Pause, Play } from "lucide-react";
import { useMemo, useRef } from "react";

import { formatMs } from "../../lib/pipeline";
import type { RunTree } from "../../lib/runtree";

const BAR = { oiii: "bg-oiii", halpha: "bg-halpha", sii: "bg-sii", star: "bg-strong" } as const;

interface Props {
  tree: RunTree;
  t: number | null;
  live: boolean;
  playing: boolean;
  onPlay: () => void;
  onPause: () => void;
  onScrub: (t: number) => void;
}

export function Scrubber({ tree, t, live, playing, onPlay, onPause, onScrub }: Props) {
  const track = useRef<HTMLDivElement>(null);
  const duration = Math.max(1, tree.duration);
  const now = t ?? duration;

  const bars = useMemo(() => {
    const out: { id: string; lane: number; from: number; to: number; channel: keyof typeof BAR; error: boolean }[] = [];
    for (const n of tree.nodes.values()) {
      if (n.kind !== "step" || !n.step) continue;
      const s = n.step;
      out.push({
        id: n.id,
        lane: Math.min(2, n.depth - 1),
        from: s.started_ms,
        to: s.ended_ms ?? duration,
        channel: n.channel,
        error: s.status === "error",
      });
    }
    return out;
  }, [tree, duration]);

  const at = (clientX: number) => {
    const r = track.current!.getBoundingClientRect();
    return Math.min(duration, Math.max(0, ((clientX - r.left) / r.width) * duration));
  };

  return (
    <div className="flex items-center gap-3">
      <button
        type="button"
        onClick={playing ? onPause : onPlay}
        disabled={live}
        aria-label={playing ? "Pause the replay" : "Replay the run"}
        title={playing ? "Pause" : "Replay"}
        className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-line/[0.08] text-strong transition-[background-color,transform] duration-150 hover:bg-line/[0.14] active:scale-[0.94] disabled:pointer-events-none disabled:opacity-40"
      >
        {playing ? <Pause className="h-3.5 w-3.5 fill-current" /> : <Play className="ml-0.5 h-3.5 w-3.5 fill-current" />}
      </button>

      <div
        ref={track}
        role="slider"
        tabIndex={live ? -1 : 0}
        aria-label="Moment of the run"
        aria-valuemin={0}
        aria-valuemax={Math.round(duration)}
        aria-valuenow={Math.round(now)}
        aria-valuetext={`${formatMs(now)} of ${formatMs(duration)}`}
        aria-disabled={live || undefined}
        className={clsx(
          "relative h-8 min-w-0 flex-1 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-line/40",
          live ? "cursor-default" : "cursor-pointer",
        )}
        onPointerDown={(e) => {
          if (live) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          onScrub(at(e.clientX));
        }}
        onPointerMove={(e) => {
          if (!live && e.currentTarget.hasPointerCapture(e.pointerId)) onScrub(at(e.clientX));
        }}
        onKeyDown={(e) => {
          if (live) return;
          const step = duration / 50;
          if (e.key === "ArrowRight" || e.key === "ArrowUp") onScrub(Math.min(duration, now + step));
          else if (e.key === "ArrowLeft" || e.key === "ArrowDown") onScrub(Math.max(0, now - step));
          else if (e.key === "Home") onScrub(0);
          else if (e.key === "End") onScrub(duration);
          else return;
          e.preventDefault();
        }}
      >
        <div className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-line/10" aria-hidden />
        {bars.map((b) => (
          <span
            key={b.id}
            aria-hidden
            className={clsx(
              "absolute h-[5px] rounded-full transition-opacity duration-150",
              b.error ? "bg-danger" : BAR[b.channel],
              b.from > now ? "opacity-25" : "opacity-90",
            )}
            style={{
              left: `${(b.from / duration) * 100}%`,
              width: `max(3px, ${((b.to - b.from) / duration) * 100}%)`,
              top: 5 + b.lane * 8,
            }}
          />
        ))}
        <span
          aria-hidden
          className="pointer-events-none absolute inset-y-0 w-px bg-strong"
          style={{ left: `${(now / duration) * 100}%` }}
        >
          <span className="absolute -left-[3px] -top-[3px] h-[7px] w-[7px] rounded-full bg-strong" />
        </span>
      </div>

      <span className="tabular w-[7.5rem] shrink-0 text-right text-xs text-muted" aria-hidden>
        {formatMs(now)} / {formatMs(duration)}
      </span>
    </div>
  );
}
