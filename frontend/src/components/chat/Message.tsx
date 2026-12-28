import clsx from "clsx";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { memo, useState, type ReactNode } from "react";

import type { SafetyInfo, Source, TraceStep } from "../../api";
import { stations } from "../../lib/run";
import { Markdown } from "./Markdown";
import { RunStrip } from "./RunStrip";
import { Sources } from "./Sources";
import { AnswerBody } from "./StudyViews";

export interface Turn {
  role: "user" | "assistant";
  /** What is on screen: the current draft while live, the final answer after. */
  content: string;
  sources?: Source[];
  error?: string;
  safety?: SafetyInfo;
  // -- the live run ----------------------------------------------------------
  live?: boolean;
  steps?: TraceStep[];
  tool?: string;
  /** "answer" while the agent writes, "revision" when the reviewer rewrites. */
  draftKind?: string;
  /** From `final`: ok | flagged | refused | off_topic | blocked | redacted
   *  | repaired | chat | declined. */
  outcome?: string;
  traceId?: string | null;
  /** The draft the guard withdrew, kept just long enough to leave visibly. */
  withdrawn?: string;
  /** Written by the page itself (a "/" command's reply), never by the model
   *  and never saved. */
  local?: boolean;
}

function MessageView({ turn }: { turn: Turn }) {
  if (turn.role === "user") {
    return (
      <div className="flex justify-end">
        <p className="max-w-[85%] whitespace-pre-wrap rounded-xl bg-plate-2 px-4 py-2.5 text-base text-strong">
          {turn.content}
        </p>
      </div>
    );
  }

  const hasRun = (turn.steps?.length ?? 0) > 0;
  const waiting = turn.live && !turn.content;

  return (
    <article className="flex flex-col gap-4">
      {(hasRun || turn.live) && (
        <RunStrip
          steps={turn.steps ?? []}
          finished={!turn.live}
          traceId={turn.traceId}
          tool={turn.tool}
        />
      )}

      {turn.withdrawn && <Withdrawn text={turn.withdrawn} />}
      {turn.outcome && <Verdict outcome={turn.outcome} safety={turn.safety} />}

      {waiting && <Activity turn={turn} />}

      {turn.live && turn.draftKind === "revision" && turn.content && (
        <p className="text-sm text-muted">
          The review found a problem with the first draft and is rewriting it.
        </p>
      )}

      {turn.content && (
        // Keyed on the draft kind and the outcome, so a rewrite (revision,
        // redaction, retraction) develops in fresh rather than morphing.
        <div
          key={`${turn.draftKind ?? ""}:${turn.outcome ?? "live"}`}
          className={clsx(
            "animate-develop",
            turn.live ? "ink-developing" : "ink-fixed",
            (turn.outcome === "refused" || turn.outcome === "off_topic") && "text-muted",
          )}
          aria-live={turn.live ? "off" : "polite"}
          aria-busy={turn.live || undefined}
        >
          {turn.local ? (
            <div className="text-muted">
              <Markdown>{turn.content}</Markdown>
            </div>
          ) : (
            <AnswerBody content={turn.content} live={turn.live} />
          )}
        </div>
      )}

      {turn.error && (
        <p role="alert" className="rounded-md border border-danger/30 bg-danger/[0.08] px-3 py-2 text-sm text-danger">
          {turn.error}
        </p>
      )}

      {turn.sources && turn.sources.length > 0 && <Sources sources={turn.sources} />}
    </article>
  );
}

/** Memoized, because the chat page re-renders on every keystroke in the
 *  composer and on every streamed frame, and each time every earlier message
 *  re-rendered with it. Finished turns keep their object identity (only the
 *  live, last one is replaced), so memo skips them all. */
export const Message = memo(MessageView);

/** One line on what the run is doing before the first word arrives. Read off
 *  the station that is working, so it is never a generic "thinking". */
function Activity({ turn }: { turn: Turn }) {
  const running = stations(turn.steps ?? [], false).filter((s) => s.state === "running");
  const current = running[running.length - 1];
  const text = current
    ? ACTIVITY[current.id] ?? `${current.label}…`
    : turn.tool
      ? "Searching your documents…"
      : "Starting…";
  return (
    <p className="flex items-center gap-2 text-sm text-muted" role="status">
      <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" aria-hidden />
      {text}
    </p>
  );
}

const ACTIVITY: Record<string, string> = {
  screen: "Checking the question…",
  gate: "Checking your documents cover this…",
  agent: "Choosing how to search…",
  vector: "Searching by meaning…",
  graph: "Following connections in the graph…",
  keyword: "Looking for the exact terms…",
  fuse: "Merging what the searches found…",
  rerank: "Ranking the best passages…",
  review: "Reviewing the draft…",
  cite: "Checking the citations…",
  guard: "Running the output guard…",
};

/** What the guard (or the gate) decided, when it decided anything a reader
 *  should know about. A clean answer says nothing. */
function Verdict({ outcome, safety }: { outcome: string; safety?: SafetyInfo }) {
  const reasons = safety?.reasons?.length ? safety.reasons.join(", ") : "";
  if (outcome === "blocked") {
    return (
      <Note tone="danger" icon={<ShieldAlert className="h-4 w-4" />}>
        {safety?.stage === "input"
          ? "The input guard stopped this question before anything ran."
          : "The output guard withheld the answer that was being written."}
        {reasons && <span className="text-muted"> Reason: {reasons}.</span>}
      </Note>
    );
  }
  if (outcome === "redacted") {
    return (
      <Note tone="caution" icon={<ShieldCheck className="h-4 w-4" />}>
        The output guard rewrote this answer to remove sensitive details.
        {reasons && <span className="text-muted"> {reasons}.</span>}
      </Note>
    );
  }
  if (outcome === "repaired") {
    return (
      <Note tone="caution" icon={<ShieldCheck className="h-4 w-4" />}>
        Checked against your documents: statements they don&rsquo;t support were corrected or
        removed.
      </Note>
    );
  }
  if (outcome === "flagged") {
    return (
      <Note tone="caution" icon={<ShieldAlert className="h-4 w-4" />}>
        The output guard flagged this answer. Check it against the sources.
        {reasons && <span className="text-muted"> {reasons}.</span>}
      </Note>
    );
  }
  return null;
}

function Note({
  tone,
  icon,
  children,
}: {
  tone: "danger" | "caution";
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <p
      className={clsx(
        "flex items-start gap-2 text-sm animate-develop",
        tone === "danger" ? "text-danger" : "text-caution",
      )}
    >
      <span className="mt-0.5 shrink-0">{icon}</span>
      <span>{children}</span>
    </p>
  );
}

/** The draft the guard pulled back. It does not vanish: it dims, blurs and
 *  folds away, so the reader sees that something was withdrawn rather than
 *  wondering where the paragraph went. Then it is gone from the page. */
function Withdrawn({ text }: { text: string }) {
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <div
      aria-hidden
      className="grid motion-safe:animate-[withdraw_700ms_cubic-bezier(0.77,0,0.175,1)_200ms_both] motion-reduce:animate-[fade_300ms_reverse_both]"
      onAnimationEnd={() => setGone(true)}
    >
      <div className="min-h-0 overflow-hidden text-body line-through decoration-danger/40">
        <Markdown>{text}</Markdown>
      </div>
    </div>
  );
}
