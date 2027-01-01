import clsx from "clsx";
import { RotateCcw, ShieldAlert, ShieldCheck } from "lucide-react";
import { memo, useState, type ReactNode } from "react";

import type { SafetyInfo } from "../../api";
import type { Turn } from "../../lib/conversations";
import { plannedQuestions, stations } from "../../lib/run";
import { Markdown } from "./Markdown";
import { RunStrip } from "./RunStrip";
import { Sources } from "./Sources";
import { AnswerBody } from "./StudyViews";

function MessageView({
  turn,
  onAskAgain,
}: {
  turn: Turn;
  /** Given for the last turn only: its question, asked once more. */
  onAskAgain?: () => void;
}) {
  if (turn.role === "user") {
    return <Asked text={turn.content} />;
  }

  const hasRun = (turn.steps?.length ?? 0) > 0;
  const waiting = turn.live && (!turn.content || turn.reconnecting);

  return (
    <article className="flex flex-col gap-4">
      {(hasRun || turn.live) && (
        <RunStrip
          steps={turn.steps ?? []}
          finished={!turn.live}
          traceId={turn.traceId}
          tool={turn.tool}
          command={turn.command}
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
        // Keyed on the draft kind and on what the guard changed, so a rewrite
        // (revision, redaction, retraction) develops in fresh rather than
        // morphing. A draft that was confirmed as it is stays: somebody may be
        // writing in it, in the answer boxes of an exam paper.
        <div
          key={`${turn.draftKind ?? ""}:${turn.outcome && turn.outcome !== "ok" ? turn.outcome : "draft"}`}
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
            <AnswerBody content={turn.content} live={turn.live} planned={plannedQuestions(turn.steps)} />
          )}
        </div>
      )}

      {turn.error && !turn.unanswered && (
        <p role="alert" className="rounded-md border border-danger/30 bg-danger/[0.08] px-3 py-2 text-sm text-danger">
          {turn.error}
        </p>
      )}
      {turn.error && turn.unanswered && (
        <div
          role="status"
          className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-line/15 px-3 py-2 text-sm text-body"
        >
          <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            <p>{turn.error}</p>
            {turn.errorDetail && <p className="mt-0.5 text-muted">{turn.errorDetail}</p>}
          </div>
          {onAskAgain && (
            <button
              type="button"
              onClick={onAskAgain}
              className="flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-line/20 px-3 text-strong transition-colors hover:border-line/40"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Ask again
            </button>
          )}
        </div>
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

// A sheet of answers sent to be marked can be pages long.
const LONG = 700;
const LONG_LINES = 12;

/** What the person sent. A long message is folded, so the reply stays near,
 *  and answers from a sheet are named rather than shown as they were sent. */
function Asked({ text }: { text: string }) {
  const answers = sentAnswers(text);
  const long = !!answers || text.length > LONG || text.split("\n").length > LONG_LINES;
  const [all, setAll] = useState(false);
  return (
    <div className="flex justify-end">
      <div className="max-w-[85%] rounded-xl bg-plate-2 px-4 py-2.5 text-base text-strong">
        {answers && !all ? (
          <p dir="auto">{answers}</p>
        ) : (
          <p dir="auto" className={clsx("whitespace-pre-wrap [overflow-wrap:anywhere]", long && !all && "line-clamp-6")}>
            {text}
          </p>
        )}
        {long && (
          <button
            type="button"
            aria-expanded={all}
            onClick={() => setAll((a) => !a)}
            className="mt-1 text-sm text-muted transition-colors hover:text-strong"
          >
            {all ? "Show less" : answers ? "Show what I wrote" : "Show all of it"}
          </button>
        )}
      </div>
    </div>
  );
}

/** "Mark my answers to questions 1 and 3 of Circuits: mock exam", for the
 *  message a sheet sends (Practice.tsx). */
function sentAnswers(text: string): string | null {
  const title = /^\/mark\s+(?!Q\d+:)(.+)\n/.exec(text)?.[1];
  const numbers = [...text.matchAll(/^Q(\d+):/gm)].map((m) => m[1]);
  if (!title || numbers.length === 0) return null;
  const last = numbers.pop()!;
  return numbers.length
    ? `Mark my answers to questions ${numbers.join(", ")} and ${last} of ${title}`
    : `Mark my answer to question ${last} of ${title}`;
}

/** One line on what the run is doing before the first word arrives. Read off
 *  the station that is working, so it is never a generic "thinking". */
function Activity({ turn }: { turn: Turn }) {
  const running = stations(turn.steps ?? [], false, turn.command).filter((s) => s.state === "running");
  const current = running[running.length - 1];
  const text = turn.reconnecting
    ? "The connection dropped. Picking your answer up again…"
    : current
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
  plan: "Planning the questions…",
  write: "Writing the questions…",
  check: "Solving every question again, to check it…",
  mark: "Marking your answers, step by step…",
  explain: "Preparing the explanation…",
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
