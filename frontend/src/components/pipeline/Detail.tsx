// What the detail plate shows for the stars that are not steps: the question
// at the core (with its answer, when this page traced it) and a passage a
// search returned.

import clsx from "clsx";
import { X } from "lucide-react";
import type { ReactNode } from "react";

import type { TraceAnswer } from "../../api";
import { fileName } from "../../lib/marks";
import { formatMs } from "../../lib/pipeline";
import { samePassage, type RunTree, type SkyNode } from "../../lib/runtree";

const DOT = { oiii: "bg-oiii", halpha: "bg-halpha", sii: "bg-sii", star: "bg-strong" } as const;

const OUTCOME: Record<string, string> = {
  ok: "Answered",
  flagged: "Answered, flagged by the guard",
  refused: "Not covered by your documents",
  off_topic: "Off topic",
  blocked: "Withheld by the guard",
  redacted: "Answered, sensitive details removed",
  repaired: "Answered, unsupported statements corrected",
  chat: "Small talk, answered by the router",
  declined: "Not about your documents, declined",
};

function Shell({
  label,
  dot,
  title,
  sub,
  onClose,
  children,
}: {
  label: string;
  dot: string;
  title: ReactNode;
  sub?: ReactNode;
  onClose: () => void;
  children?: ReactNode;
}) {
  return (
    <aside aria-label={label} className="plate flex flex-col gap-4 p-5 animate-sheet-in sm:animate-slide-in-right">
      <header className="flex items-start gap-3">
        <span className={clsx("mt-2 h-2 w-2 shrink-0 rounded-full", dot)} aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold leading-snug text-strong [font-stretch:110%]">{title}</h2>
          {sub && <p className="mt-1 text-sm text-body">{sub}</p>}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close detail"
          className="-mr-1 -mt-1 rounded-md p-1.5 text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
        >
          <X className="h-4 w-4" />
        </button>
      </header>
      {children}
    </aside>
  );
}

export function RootDetail({
  tree,
  title,
  kind,
  answer,
  onClose,
}: {
  tree: RunTree;
  title: string;
  kind: string;
  answer: TraceAnswer | null;
  onClose: () => void;
}) {
  let steps = 0;
  let failed = 0;
  for (const n of tree.nodes.values()) {
    if (n.kind !== "step") continue;
    steps++;
    if (n.step?.status === "error") failed++;
  }
  return (
    <Shell
      label="The run"
      dot="bg-strong"
      title={tree.template ? (kind === "ingest" ? "A document, waiting" : "Your question goes here") : title}
      sub={
        tree.template
          ? "Each star around this one is a stage the run passes through. Run a question, or open a past run, and they light up in order."
          : `${kind}, ${steps} steps in ${formatMs(tree.duration)}${failed ? `, ${failed} failed` : ""}.`
      }
      onClose={onClose}
    >
      {answer && (
        <section className="animate-develop">
          <h3 className="mb-2 text-sm font-semibold text-strong">{OUTCOME[answer.outcome] ?? answer.outcome}</h3>
          <p className="ink-fixed whitespace-pre-wrap text-body">{answer.answer}</p>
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
      )}
    </Shell>
  );
}

export function PassageDetail({
  tree,
  node,
  onClose,
  onSelect,
}: {
  tree: RunTree;
  node: SkyNode;
  onClose: () => void;
  onSelect: (id: string) => void;
}) {
  const p = node.passage!;
  const search = tree.nodes.get(node.parent!)!;
  const twins = samePassage(tree, node);
  return (
    <Shell
      label={`${node.label}, passage detail`}
      dot={DOT[node.channel]}
      title={<span className="break-words">{node.label}</span>}
      sub={`Number ${p.rank} from ${search.label.toLowerCase()}${p.wasRank !== null ? ` (number ${p.wasRank} before reranking)` : ""}.`}
      onClose={onClose}
    >
      {p.snippet && (
        <p className="whitespace-pre-wrap rounded-md bg-plate-2 p-3 text-sm text-body">{p.snippet}</p>
      )}
      <dl className="tabular grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 border-y border-line/10 py-3 text-sm">
        {p.score !== null && (
          <>
            <dt className="text-muted">Score</dt>
            <dd className="text-strong">{p.score.toFixed(4)}</dd>
          </>
        )}
        <dt className="text-muted">Passage</dt>
        <dd className="truncate font-mono text-xs leading-5 text-body" title={p.chunkId}>
          {p.chunkId}
        </dd>
        <dt className="text-muted">File</dt>
        <dd className="truncate font-mono text-xs leading-5 text-body" title={p.source}>
          {p.source}
        </dd>
      </dl>
      <section>
        <h3 className="mb-2 text-sm font-semibold text-strong">Also found by</h3>
        {twins.length === 0 ? (
          <p className="text-sm text-muted">No other search in this call returned it.</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {twins.map((t) => (
              <li key={t.id}>
                <button
                  type="button"
                  onClick={() => onSelect(t.id)}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm text-body transition-colors hover:bg-line/[0.06] hover:text-strong"
                >
                  <span className={clsx("h-1.5 w-1.5 rounded-full", DOT[t.channel])} aria-hidden />
                  {tree.nodes.get(t.parent!)!.label}, number {t.passage!.rank}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </Shell>
  );
}

/** Open or fold a star's branch, from its detail plate. */
export function BranchToggle({ node, folded, onToggle }: { node: SkyNode; folded: boolean; onToggle: (open: boolean) => void }) {
  if (node.children.length === 0) return null;
  const n = node.children.length;
  return (
    <button
      type="button"
      onClick={() => onToggle(folded)}
      className="self-start rounded-full bg-line/[0.08] px-3 py-1.5 text-sm font-medium text-strong transition-[background-color,transform] duration-150 hover:bg-line/[0.14] active:scale-[0.97]"
    >
      {folded ? `Open its ${n} ${n === 1 ? "branch" : "branches"}` : "Fold this branch"}
    </button>
  );
}
