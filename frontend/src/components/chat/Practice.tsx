import clsx from "clsx";
import { Eye, EyeOff, Lightbulb, PenLine, Printer, RotateCcw } from "lucide-react";
import { createContext, Fragment, memo, useContext, useEffect, useId, useMemo, useRef, useState } from "react";

import { useAnswers, written, type Draft } from "../../lib/answers";
import { blankMark } from "../../lib/marks";
import { firstWords, mapBlanks, paperFacts, quizName, type Quiz, type QuizQuestion } from "../../lib/study";
import { Button, Textarea } from "../ui";
import { Blanks } from "./Blank";
import { Inline, Markdown } from "./Markdown";
import { PrintSheet } from "./PrintSheet";

/** How a sheet of questions sends something to the chat it stands in. */
export const SheetChat = createContext<{ send: (text: string) => void; busy: boolean } | null>(null);

/** The longest message the server takes (api/schemas.py). */
const MAX_MESSAGE = 8000;

/** Questions to work on: an exam paper, a few problems or a quiz.
 *
 *  A quiz checks an option the moment it is picked. A paper is sat first: its
 *  options can be changed, its written answers are marked when asked for, and
 *  each solution stays closed until it is opened. */
export function Practice({
  quiz,
  live,
  total,
}: {
  quiz: Quiz;
  /** The rest of it is still being written. */
  live?: boolean;
  /** How many questions there will be, once that is planned. */
  total?: number;
}) {
  const { paper, questions } = quiz;
  const [draftOf, change, clear] = useAnswers();
  const [shown, setShown] = useState<Record<number, boolean>>({});
  const [printing, setPrinting] = useState<"questions" | "solutions" | null>(null);

  const drafts = questions.map(draftOf);
  const atOnce = (q: QuizQuestion) => !paper && !!q.correct;
  const isOpen = (i: number) => !!shown[i] || (atOnce(questions[i]) && !!drafts[i].pick);

  return (
    <div className="flex flex-col gap-4">
      {!paper && quiz.before && <Markdown>{quiz.before}</Markdown>}
      <section className="plate overflow-hidden" aria-label={paper?.title ?? "Quiz"}>
        {paper && (
          <header className="flex flex-col gap-2.5 px-4 py-5 sm:px-6">
            <h2 className="display text-xl" dir="auto">{paper.title}</h2>
            <p className="tabular text-sm text-body">{paperFacts(paper)}</p>
            {paper.modelled && <p className="text-sm text-muted">Modelled on {paper.modelled}.</p>}
            {paper.instructions && <Markdown>{paper.instructions}</Markdown>}
            {!live && (
              <div className="mt-1 flex flex-wrap gap-2">
                <Button size="sm" onClick={() => setPrinting("questions")}>
                  <Printer className="h-3.5 w-3.5" />
                  Print the questions
                </Button>
                <Button size="sm" onClick={() => setPrinting("solutions")}>
                  <Printer className="h-3.5 w-3.5" />
                  Print with solutions
                </Button>
              </div>
            )}
          </header>
        )}
        <ol>
          {questions.map((q, i) => (
            <Fragment key={i}>
              {q.section && (
                <li className="border-t border-line/10 bg-line/[0.04] px-4 py-2.5 sm:px-6">
                  <h3 className="text-sm font-semibold text-strong" dir="auto">{q.section}</h3>
                </li>
              )}
              <Question
                q={q}
                quiz={quiz}
                draft={drafts[i]}
                open={isOpen(i)}
                atOnce={atOnce(q)}
                first={i === 0 && !paper}
                onChange={(patch) => change(q, patch)}
                onToggle={() => setShown((s) => ({ ...s, [i]: !isOpen(i) }))}
              />
              {q.tail && (
                <li className="border-t border-line/10 px-4 py-4 sm:px-6">
                  <Markdown>{q.tail}</Markdown>
                </li>
              )}
            </Fragment>
          ))}
        </ol>
        {live ? (
          <p
            role="status"
            className="flex items-center gap-2 border-t border-line/10 px-4 py-4 text-sm text-muted sm:px-6"
          >
            <span className="h-1.5 w-1.5 shrink-0 animate-twinkle rounded-full bg-strong" aria-hidden />
            {comingNext(questions.length, total)}
          </p>
        ) : (
          <Ending
            quiz={quiz}
            drafts={drafts}
            opened={questions.filter((_, i) => isOpen(i)).length}
            onShowAll={(all) => setShown(Object.fromEntries(questions.map((_, i) => [i, all])))}
            onClear={() => {
              setShown({});
              questions.forEach(clear);
            }}
          />
        )}
      </section>
      {quiz.after && (
        <div className="text-sm text-muted">
          <Markdown>{quiz.after}</Markdown>
        </div>
      )}
      {printing && paper && (
        <PrintSheet quiz={quiz} solutions={printing === "solutions"} onDone={() => setPrinting(null)} />
      )}
    </div>
  );
}

function comingNext(here: number, total?: number): string {
  if (!total) return "Writing the questions…";
  if (here === 0) return `Writing and checking ${total} questions. The first one comes in under a minute.`;
  if (here < total) return `${here} of ${total} questions are ready. You can start while the rest are written and checked.`;
  return "Every question is here. Checking the whole paper once more…";
}

// -- one question -----------------------------------------------------------------

const Question = memo(
  function Question({
    q,
    quiz,
    draft,
    open,
    atOnce,
    first,
    onChange,
    onToggle,
  }: {
    q: QuizQuestion;
    quiz: Quiz;
    draft: Draft;
    /** Its solution is open. */
    open: boolean;
    /** Checked as soon as an option is picked. */
    atOnce: boolean;
    first: boolean;
    onChange: (patch: Partial<Draft>) => void;
    onToggle: () => void;
  }) {
    const chat = useContext(SheetChat);
    const id = useId();
    const sheet = useMemo(() => mapBlanks(q.prompt, blankMark), [q.prompt]);
    const hasOptions = q.options.length >= 2;
    const answer = written(q, draft);
    const solution = quiz.paper ? "solution" : "answer";

    return (
      <li className={clsx("flex animate-develop flex-col gap-4 px-4 py-5 sm:px-6", !first && "border-t border-line/10")}>
        <div className="flex items-baseline justify-between gap-4">
          <h3 className="text-base font-semibold text-strong">Question {q.number}</h3>
          <p className="tabular text-right text-sm text-muted">{[q.kind, q.marks].filter(Boolean).join(" · ")}</p>
        </div>

        {q.prompt && (
          <Blanks.Provider
            value={{
              values: draft.cells,
              write: (index, value) => onChange({ cells: { ...draft.cells, [index]: value } }),
            }}
          >
            <Markdown>{sheet.text}</Markdown>
          </Blanks.Provider>
        )}

        {q.options.length > 0 && (
          <div className="flex flex-col gap-1.5" role="group" aria-label={`Options for question ${q.number}`}>
            {q.options.map((o) => {
              const chosen = draft.pick === o.letter;
              const isRight = open && q.correct === o.letter;
              const isWrong = open && chosen && q.correct !== null && !isRight;
              return (
                <button
                  key={o.letter}
                  type="button"
                  disabled={open}
                  onClick={() => onChange({ pick: chosen ? "" : o.letter })}
                  aria-pressed={chosen}
                  className={clsx(
                    "flex items-baseline gap-3 rounded-md border px-3 py-2 text-left transition-colors",
                    isRight
                      ? "border-positive/50 bg-positive/[0.08] text-strong"
                      : isWrong
                        ? "border-danger/50 bg-danger/[0.08] text-strong"
                        : chosen
                          ? "border-star/60 bg-line/[0.07] text-strong"
                          : "border-line/15 text-body enabled:hover:border-line/35 enabled:hover:text-strong",
                  )}
                >
                  <span className="tabular w-4 shrink-0 font-semibold">{o.letter}</span>
                  <span className="min-w-0 flex-1"><Inline>{o.text}</Inline></span>
                  {(isRight || isWrong) && (
                    <span className={clsx("shrink-0 text-sm", isRight ? "text-positive" : "text-danger")}>
                      {isRight ? (chosen ? "Your answer, right" : "Right answer") : "Your answer, wrong"}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}

        {!hasOptions && (
          <div>
            <label htmlFor={id} className="mb-1.5 block text-sm font-medium text-body">
              {sheet.count > 0 ? "Your working" : "Your answer"}
            </label>
            <GrowingText
              id={id}
              value={draft.text}
              rows={Math.min(6, Math.max(2, Math.round((parseFloat(q.marks) || 3) / 2)))}
              placeholder={quiz.paper ? whatToWrite(q) : undefined}
              onChange={(text) => onChange({ text })}
            />
          </div>
        )}

        {open && (
          <div className="animate-develop rounded-lg bg-line/[0.05] px-4 py-3.5">
            <p className="mb-2 text-sm font-semibold text-strong">{quiz.paper ? "Solution" : "Answer"}</p>
            <Markdown>{q.answer}</Markdown>
          </div>
        )}

        <div className="-mx-2.5 -mb-1.5 flex flex-wrap gap-x-1">
          {!(atOnce && draft.pick) && (
            <Button size="sm" variant="ghost" onClick={onToggle} aria-expanded={open}>
              {open ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              {open ? `Hide the ${solution}` : `Show the ${solution}`}
            </Button>
          )}
          {chat && (
            <Button
              size="sm"
              variant="ghost"
              disabled={chat.busy}
              onClick={() => chat.send(about(quiz, q, open ? "Explain the answer to" : "Give me a hint for"))}
            >
              <Lightbulb className="h-3.5 w-3.5" />
              {open ? "Explain it to me" : "Get a hint"}
            </Button>
          )}
          {chat && !hasOptions && (
            <Button
              size="sm"
              variant="ghost"
              disabled={chat.busy || !answer}
              title={answer ? undefined : "Write an answer first"}
              onClick={() => chat.send(toMark(quiz, [[q, answer]]))}
            >
              <PenLine className="h-3.5 w-3.5" />
              Mark this answer
            </Button>
          )}
        </div>
      </li>
    );
  },
  // The handlers are made anew on every keystroke elsewhere on the sheet; they
  // do the same work as long as the question and its draft are the same.
  (a, b) =>
    a.draft === b.draft && a.open === b.open && a.atOnce === b.atOnce && a.first === b.first &&
    a.q.prompt === b.q.prompt && a.q.answer === b.q.answer && a.q.number === b.q.number &&
    a.quiz.paper?.title === b.quiz.paper?.title,
);

/** The hint in an empty answer box. The kinds are those of `KINDS`
 *  (src/graphrag/exams/prompts.py). */
function whatToWrite(q: QuizQuestion): string {
  if (q.kind === "Fill in the blank") return "The missing word or value";
  if (q.kind === "Matching") return "The pairs, such as 1-c, 2-a";
  if (/\b(?:draw|sketch|plot)\b/i.test(q.prompt)) {
    return "Show each step. Put a drawing into words: its points, or what is below what";
  }
  return "Show each step: the steps earn marks too";
}

/** A box that grows with what is written in it. */
function GrowingText({
  id,
  value,
  rows,
  placeholder,
  onChange,
}: {
  id: string;
  value: string;
  rows: number;
  placeholder?: string;
  onChange: (value: string) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`; // its borders
  }, [value]);
  return (
    <Textarea
      id={id}
      ref={ref}
      value={value}
      rows={rows}
      dir="auto"
      placeholder={placeholder}
      onChange={(e) => onChange(e.target.value)}
      className="resize-none overflow-hidden text-base leading-relaxed"
    />
  );
}

// -- the end of the sheet -----------------------------------------------------------

function Ending({
  quiz,
  drafts,
  opened,
  onShowAll,
  onClear,
}: {
  quiz: Quiz;
  drafts: Draft[];
  opened: number;
  onShowAll: (all: boolean) => void;
  onClear: () => void;
}) {
  const chat = useContext(SheetChat);
  const [sure, setSure] = useState(false);
  const { paper, questions } = quiz;
  const answers = questions
    .map((q, i): [QuizQuestion, string] => [q, written(q, drafts[i])])
    .filter(([, text]) => text);

  // A quiz checks its options itself; only what is written needs a marker.
  const needsMarker = !!paper || questions.some((q) => !q.correct);
  const unmarked = paper ? answers : answers.filter(([q]) => !q.correct);
  const message = toMark(quiz, unmarked);
  const tooLong = message.length > MAX_MESSAGE;
  const checked = paper ? [] : questions.filter((q, i) => q.correct && drafts[i].pick);
  const right = checked.filter((q) => drafts[questions.indexOf(q)].pick === q.correct);
  const progress =
    checked.length > 0
      ? `${right.length} of ${checked.length} right so far`
      : answers.length > 0
        ? `${answers.length} of ${questions.length} answered`
        : needsMarker
          ? "Write an answer, then have it marked step by step."
          : "Pick an answer to check it.";

  const quiet = "text-sm text-muted transition-colors hover:text-strong";
  return (
    <div className="flex flex-col gap-3 border-t border-line/10 px-4 py-5 sm:px-6">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5">
        {chat && needsMarker && (
          <Button
            variant="primary"
            disabled={chat.busy || unmarked.length === 0 || tooLong}
            onClick={() => chat.send(message)}
          >
            Mark my answers
          </Button>
        )}
        <p className="tabular min-w-0 flex-1 basis-40 text-sm text-body" aria-live="polite">
          {progress}
        </p>
      </div>
      {tooLong && (
        <p className="text-sm text-caution">
          Together your answers are longer than one message can be. Use “Mark this answer” under each
          of the long ones.
        </p>
      )}
      {sure ? (
        <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-body" role="alert">
          This deletes everything you wrote on this sheet.
          <button
            type="button"
            className="font-medium text-danger hover:underline"
            onClick={() => {
              setSure(false);
              onClear();
            }}
          >
            Delete my answers
          </button>
          <button type="button" className={quiet} onClick={() => setSure(false)}>
            Keep them
          </button>
        </p>
      ) : (
        <div className="flex flex-wrap gap-x-5 gap-y-1.5">
          <button
            type="button"
            className={clsx(quiet, "flex items-center gap-1.5")}
            onClick={() => onShowAll(opened < questions.length)}
          >
            {opened < questions.length ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
            {opened < questions.length ? "Show every" : "Hide every"} {paper ? "solution" : "answer"}
          </button>
          {(answers.length > 0 || opened > 0) && (
            <button
              type="button"
              className={clsx(quiet, "flex items-center gap-1.5")}
              onClick={() => (drafts.some((d) => d.text.trim() || Object.keys(d.cells).length) ? setSure(true) : onClear())}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Start again
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// -- what is sent to the chat ---------------------------------------------------------

/** Answers as the marker reads them: each under the number of its question
 *  (`split_answers`, src/graphrag/exams/marking.py). A line that itself starts
 *  like a label ("Q1 = C V") is set off from them. */
function toMark(quiz: Quiz, answers: [QuizQuestion, string][]): string {
  const own = (text: string) =>
    text.replace(/^([ \t]*)(?=(?:\*\*)?(?:Q(?:uestion)?|السؤال|سؤال|س)\.?[ \t]*\d)/gim, "$1• ");
  const parts = answers.map(([q, text]) => `Q${q.number}:${text.startsWith("|") ? "\n" : " "}${own(text)}`);
  return `/mark ${quizName(quiz)}\n${parts.join("\n\n")}`;
}

/** A message about one question, which names the sheet it is on: a chat can
 *  hold several. */
function about(quiz: Quiz, q: QuizQuestion, what: string): string {
  const start = quiz.paper ? "" : firstWords(q);
  return start ? `${what} Q${q.number}, "${start}".` : `${what} Q${q.number} of "${quizName(quiz)}".`;
}
