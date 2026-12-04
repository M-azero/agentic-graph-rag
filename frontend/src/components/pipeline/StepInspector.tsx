// What one block received and returned. The point of the whole page: a reader
// selects a star and sees the actual values, not a description of them.

import clsx from "clsx";
import { AlertTriangle, Check, Clock, MinusCircle, X } from "lucide-react";
import { useState, type ReactNode } from "react";

import type { PipelineNode, TraceStep } from "../../api";
import { formatMs, nodeChannel, type NodeRun } from "../../lib/pipeline";

const DOT = { oiii: "bg-oiii", halpha: "bg-halpha", sii: "bg-sii", star: "bg-strong" } as const;

interface Props {
  node: PipelineNode;
  run: NodeRun | undefined;
  onClose: () => void;
  /** Controls shown under the header, such as opening the star's branch. */
  children?: ReactNode;
}

export function StepInspector({ node, run, onClose, children }: Props) {
  // Which call of a repeated block is showing. Reset by keying the component on
  // the node name at the call site.
  const [index, setIndex] = useState(0);

  const steps = run?.steps ?? [];
  const at = Math.min(index, steps.length - 1);
  const step = steps[at];

  return (
    <aside
      aria-label={`${node.label}, step detail`}
      className="plate flex flex-col gap-4 p-5 animate-sheet-in sm:animate-slide-in-right"
    >
      <header className="flex items-start gap-3">
        <span className={clsx("mt-2 h-2 w-2 shrink-0 rounded-full", DOT[nodeChannel(node.name)])} aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold text-strong [font-stretch:110%]">{node.label}</h2>
          <p className="mt-1 text-sm text-body">{node.summary}</p>
          <code className="mt-2 block truncate font-mono text-xs text-muted" title={node.source}>
            {node.source}
          </code>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close step detail"
          className="-mr-1 -mt-1 rounded-md p-1.5 text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
        >
          <X className="h-4 w-4" />
        </button>
      </header>

      {children}

      {steps.length === 0 ? (
        <p className="rounded-md bg-plate-2 p-3 text-sm text-muted">
          {node.optional
            ? "This stage did not run. It is optional, so check the setting it depends on."
            : "This run has not reached this stage yet."}
        </p>
      ) : (
        <>
          {steps.length > 1 && (
            <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="Calls">
              <span className="mr-1 text-sm text-muted">Ran {steps.length} times</span>
              {steps.map((s, i) => (
                <button
                  key={s.id}
                  type="button"
                  role="tab"
                  aria-selected={i === at}
                  onClick={() => setIndex(i)}
                  className={clsx(
                    "tabular h-7 min-w-7 rounded-md px-1.5 text-xs font-medium transition-colors",
                    i === at ? "bg-star text-star-ink" : "bg-line/[0.07] text-body hover:text-strong",
                    s.status === "error" && i !== at && "text-danger",
                  )}
                >
                  {i + 1}
                </button>
              ))}
            </div>
          )}

          <StatusLine step={step} />
          {step.error && (
            <p className="rounded-md border border-danger/30 bg-danger/[0.08] p-2.5 text-sm text-danger">
              {step.error}
            </p>
          )}

          <Payload title="Received" values={step.input} />
          <Payload title="Returned" values={step.output} />
          <Payload title="Detail" values={step.meta} />
        </>
      )}
    </aside>
  );
}

function StatusLine({ step }: { step: TraceStep }) {
  const { icon, word } = {
    ok: { icon: <Check className="h-4 w-4 text-positive" />, word: "Done" },
    error: { icon: <AlertTriangle className="h-4 w-4 text-danger" />, word: "Failed" },
    running: { icon: <Clock className="h-4 w-4 animate-twinkle text-strong" />, word: "Working" },
    skipped: { icon: <MinusCircle className="h-4 w-4 text-muted" />, word: "Skipped" },
  }[step.status];

  return (
    <div className="tabular flex flex-wrap items-center gap-x-3 gap-y-1 border-y border-line/10 py-2.5 text-sm text-muted">
      <span className="flex items-center gap-1.5 font-medium text-strong">
        {icon}
        {word}
      </span>
      <span>took {formatMs(step.duration_ms)}</span>
      <span>started at {formatMs(step.started_ms)}</span>
    </div>
  );
}

function Payload({ title, values }: { title: string; values: Record<string, unknown> }) {
  const entries = Object.entries(values ?? {});
  if (entries.length === 0) return null;
  return (
    <section>
      <h3 className="mb-2 text-sm font-semibold text-strong">{title}</h3>
      <dl className="flex flex-col gap-1.5">
        {entries.map(([key, value]) => (
          <div key={key} className="rounded-md bg-plate-2 px-3 py-2">
            <dt className="font-mono text-xs text-muted">{key}</dt>
            <dd className="mt-1">
              <Value value={value} />
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
    return <span className="text-sm text-muted">none</span>;
  }
  if (typeof value === "boolean") {
    return (
      <span className={clsx("text-sm font-medium", value ? "text-positive" : "text-muted")}>
        {value ? "yes" : "no"}
      </span>
    );
  }
  if (typeof value === "number") {
    return <span className="tabular text-sm text-strong">{value.toLocaleString()}</span>;
  }
  if (typeof value === "string") {
    return (
      // Retrieved passages and answers carry their own line breaks.
      <p className="whitespace-pre-wrap break-words text-sm text-body">{value}</p>
    );
  }
  if (Array.isArray(value)) {
    return (
      <ol className="flex flex-col gap-1">
        {value.map((item, i) => (
          <li key={i} className="rounded bg-plate px-2 py-1.5">
            <Value value={item} />
          </li>
        ))}
      </ol>
    );
  }
  return (
    <dl className="flex flex-col gap-1">
      {Object.entries(value as Record<string, unknown>).map(([k, v]) => (
        <div key={k} className="flex gap-2">
          <dt className="shrink-0 font-mono text-xs text-muted">{k}</dt>
          <dd className="min-w-0 flex-1">
            <Value value={v} />
          </dd>
        </div>
      ))}
    </dl>
  );
}
