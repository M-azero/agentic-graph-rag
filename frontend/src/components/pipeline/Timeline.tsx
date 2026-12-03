// The waterfall. The diagram shows what connects to what; this shows what
// happened when — the only view where the three retrieval legs visibly
// overlap, and where a slow stage is obvious rather than inferred.

import clsx from "clsx";

import type { TraceStep } from "../../api";
import { formatMs, nodeChannel } from "../../lib/pipeline";
import { PanelTitle } from "../ui";

const FILL = { oiii: "bg-oiii", halpha: "bg-halpha", sii: "bg-sii", star: "bg-strong/70" } as const;

export function Timeline({
  steps,
  selected,
  onSelect,
}: {
  steps: TraceStep[];
  selected: string | null;
  onSelect: (name: string) => void;
}) {
  if (steps.length === 0) return null;

  // The scale is the whole run, so bars compare with each other rather than
  // each filling its own row.
  const span = Math.max(...steps.map((s) => (s.ended_ms ?? s.started_ms) || 0), 1);

  return (
    <section className="plate p-5">
      <PanelTitle hint={`${steps.length} steps over ${formatMs(span)}. The colour is the search leg or stage the step belongs to.`}>
        Timeline
      </PanelTitle>
      <ol className="flex flex-col">
        {steps.map((step) => {
          const start = (step.started_ms / span) * 100;
          const end = ((step.ended_ms ?? step.started_ms) / span) * 100;
          return (
            <li key={step.id}>
              <button
                type="button"
                onClick={() => onSelect(step.name)}
                aria-pressed={selected === step.name}
                className={clsx(
                  "flex w-full items-center gap-3 rounded-md px-2 py-1 text-left transition-colors",
                  selected === step.name ? "bg-line/[0.08]" : "hover:bg-line/[0.04]",
                )}
              >
                <span
                  className={clsx(
                    "w-44 shrink-0 truncate text-sm",
                    step.status === "error" ? "text-danger" : step.status === "skipped" ? "text-muted" : "text-body",
                  )}
                  // Nesting depth is the cheapest way to show that a retrieval
                  // leg belongs to a tool call belongs to the agent.
                  style={{ paddingLeft: step.parent_id ? 12 : 0 }}
                >
                  {step.label}
                </span>
                <span className="relative h-2 min-w-0 flex-1 rounded-full bg-line/[0.06]">
                  <span
                    className={clsx(
                      "absolute inset-y-0 rounded-full",
                      step.status === "error"
                        ? "bg-danger"
                        : step.status === "skipped"
                          ? "bg-line/20"
                          : FILL[nodeChannel(step.name)],
                      step.status === "running" && "animate-twinkle",
                    )}
                    style={{
                      left: `${start}%`,
                      // A floor, so a sub-millisecond step is still a mark.
                      width: `${Math.max(end - start, 0.6)}%`,
                    }}
                  />
                </span>
                <span className="tabular w-16 shrink-0 text-right text-xs text-muted">
                  {step.status === "running" ? "working" : formatMs(step.duration_ms)}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
