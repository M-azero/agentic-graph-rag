import clsx from "clsx";
import { ChevronLeft, ChevronRight, Download, Eye, RotateCcw, Table2 } from "lucide-react";
import { Fragment, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";

import {
  deckToText,
  hideAnswers,
  parseDeck,
  parseQuiz,
  type Deck,
  type Quiz,
  type QuizQuestion,
} from "../../lib/study";
import { Markdown } from "./Markdown";

/** An answer's body: a quiz as cards to work through, flashcards as cards to
 *  flip, anything else as Markdown. While the answer is still being written
 *  it stays Markdown, with a quiz's answers held back. */
export function AnswerBody({ content, live }: { content: string; live?: boolean }) {
  const quiz = useMemo(() => (live ? null : parseQuiz(content)), [content, live]);
  const deck = useMemo(() => (live || quiz ? null : parseDeck(content)), [content, live, quiz]);
  if (live) return <Markdown>{hideAnswers(content)}</Markdown>;
  if (quiz) return <QuizView quiz={quiz} />;
  if (deck) return <DeckView deck={deck} />;
  return <Markdown>{content}</Markdown>;
}

// -- quiz -----------------------------------------------------------------------

function QuizView({ quiz }: { quiz: Quiz }) {
  // The option picked per question, for those with options.
  const [picked, setPicked] = useState<Record<number, string>>({});
  const [shown, setShown] = useState<Record<number, boolean>>({});
  const checkable = quiz.questions.filter((q) => q.correct);
  const answered = checkable.filter((q) => picked[quiz.questions.indexOf(q)]);
  const right = answered.filter((q) => picked[quiz.questions.indexOf(q)] === q.correct);

  return (
    <div className="flex flex-col gap-4">
      {quiz.before && <Markdown>{quiz.before}</Markdown>}
      {checkable.length > 0 && (
        <p className="tabular text-sm text-muted" aria-live="polite">
          {answered.length === 0
            ? "Pick an answer to check it. Answers stay hidden until you do."
            : `${right.length} of ${answered.length} right so far` +
              (answered.length < checkable.length ? `, ${checkable.length - answered.length} to go` : "")}
        </p>
      )}
      <ol className="flex flex-col gap-3">
        {quiz.questions.map((q, i) => (
          <Fragment key={i}>
            <QuestionCard
              q={q}
              picked={picked[i]}
              open={!!shown[i] || !!picked[i]}
              onPick={(letter) => setPicked((p) => (p[i] ? p : { ...p, [i]: letter }))}
              onReveal={() => setShown((s) => ({ ...s, [i]: true }))}
            />
            {q.tail && (
              <li className="list-none pt-2">
                <Markdown>{q.tail}</Markdown>
              </li>
            )}
          </Fragment>
        ))}
      </ol>
      {quiz.after && <Markdown>{quiz.after}</Markdown>}
      {(answered.length > 0 || Object.keys(shown).length > 0) && (
        <button
          type="button"
          onClick={() => {
            setPicked({});
            setShown({});
          }}
          className="flex items-center gap-1.5 self-start text-sm text-muted transition-colors hover:text-strong"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          Start again
        </button>
      )}
    </div>
  );
}

function QuestionCard({
  q,
  picked,
  open,
  onPick,
  onReveal,
}: {
  q: QuizQuestion;
  picked?: string;
  open: boolean;
  onPick: (letter: string) => void;
  onReveal: () => void;
}) {
  const label = [q.kind, q.marks].filter(Boolean).join(" · ");
  return (
    <li className="plate flex flex-col gap-3 px-4 py-3.5">
      <p className="text-xs font-medium uppercase tracking-wide text-muted">
        Question {q.number}
        {label && <span className="normal-case tracking-normal"> · {label}</span>}
      </p>
      {q.prompt && <Markdown>{q.prompt}</Markdown>}
      {q.options.length > 0 && (
        <div className="flex flex-col gap-1.5" role="group" aria-label={`Options for question ${q.number}`}>
          {q.options.map((o) => {
            const chosen = picked === o.letter;
            const isRight = !!picked && q.correct === o.letter;
            const isWrong = chosen && q.correct !== null && q.correct !== o.letter;
            return (
              <button
                key={o.letter}
                type="button"
                disabled={!!picked || !q.correct}
                onClick={() => onPick(o.letter)}
                aria-pressed={chosen}
                className={clsx(
                  "flex items-start gap-2.5 rounded-md border px-3 py-2 text-left text-sm transition-colors",
                  isRight
                    ? "border-positive/50 bg-positive/[0.08] text-strong"
                    : isWrong
                      ? "border-danger/50 bg-danger/[0.08] text-strong"
                      : "border-line/15 text-body enabled:hover:border-line/35 enabled:hover:text-strong",
                  !q.correct && "cursor-default",
                )}
              >
                <span className="tabular w-4 shrink-0 font-semibold">{o.letter}</span>
                <span className="min-w-0">{o.text}</span>
              </button>
            );
          })}
        </div>
      )}
      {open ? (
        <div className="rounded-md border-l-2 border-line/30 bg-line/[0.04] px-3 py-2">
          {picked && q.correct && (
            <p className={clsx("mb-1 text-sm font-semibold", picked === q.correct ? "text-positive" : "text-danger")}>
              {picked === q.correct ? "Right" : `Not quite: the answer is ${q.correct}`}
            </p>
          )}
          <Markdown>{q.answer}</Markdown>
        </div>
      ) : (
        <button
          type="button"
          onClick={onReveal}
          className="flex items-center gap-1.5 self-start text-sm text-muted transition-colors hover:text-strong"
        >
          <Eye className="h-3.5 w-3.5" />
          {q.options.length > 0 && q.correct ? "Show the answer without choosing" : "Show the answer"}
        </button>
      )}
    </li>
  );
}

// -- flashcards -----------------------------------------------------------------

function DeckView({ deck }: { deck: Deck }) {
  const [at, setAt] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [table, setTable] = useState(false);
  const card = deck.cards[at];

  function go(step: number) {
    setAt((i) => (i + step + deck.cards.length) % deck.cards.length);
    setFlipped(false);
  }

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "ArrowRight") go(1);
    else if (event.key === "ArrowLeft") go(-1);
    else if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      setFlipped((f) => !f);
    }
  }

  function download() {
    const blob = new Blob([deckToText(deck.cards)], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "flashcards.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <div className="flex flex-col gap-3">
      {deck.before && <Markdown>{deck.before}</Markdown>}
      {table ? (
        <div className="prose-answer">
          <table>
            <thead>
              <tr>
                <th>Front</th>
                <th>Back</th>
              </tr>
            </thead>
            <tbody>
              {deck.cards.map((c, i) => (
                <tr key={i}>
                  <td>{c.front}</td>
                  <td>
                    {c.back}
                    {c.source && <span className="block text-xs text-muted">{c.source}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div
          role="button"
          tabIndex={0}
          aria-label={flipped ? "Card back. Press space to see the front." : "Card front. Press space to flip."}
          onClick={() => setFlipped((f) => !f)}
          onKeyDown={onKey}
          className="plate flex min-h-[10rem] cursor-pointer flex-col items-center justify-center gap-2 px-6 py-8 text-center transition-[border-color] duration-200 hover:border-line/30"
        >
          <p className="text-xs font-medium uppercase tracking-wide text-muted">
            {flipped ? "Back" : "Front"} · {at + 1} of {deck.cards.length}
          </p>
          <div key={`${at}:${flipped}`} className="animate-develop text-lg text-strong">
            <Markdown>{flipped ? card.back : card.front}</Markdown>
          </div>
          {flipped && card.source && <p className="text-xs text-muted">{card.source}</p>}
          {!flipped && <p className="text-xs text-muted">Click or press space to flip</p>}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {!table && (
          <>
            <IconButton label="Previous card" onClick={() => go(-1)}>
              <ChevronLeft className="h-4 w-4" />
            </IconButton>
            <IconButton label="Next card" onClick={() => go(1)}>
              <ChevronRight className="h-4 w-4" />
            </IconButton>
          </>
        )}
        <button
          type="button"
          onClick={() => setTable((t) => !t)}
          className="ml-auto flex h-8 items-center gap-1.5 rounded-full px-3 text-sm text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
        >
          <Table2 className="h-3.5 w-3.5" />
          {table ? "Show as cards" : "Show all"}
        </button>
        <button
          type="button"
          onClick={download}
          title="Tab-separated: import into Anki or Quizlet"
          className="flex h-8 items-center gap-1.5 rounded-full px-3 text-sm text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
        >
          <Download className="h-3.5 w-3.5" />
          Anki / Quizlet file
        </button>
      </div>
      {deck.after && <Markdown>{deck.after}</Markdown>}
    </div>
  );
}

function IconButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className="flex h-8 w-8 items-center justify-center rounded-full border border-line/15 text-body transition-colors hover:border-line/35 hover:text-strong"
    >
      {children}
    </button>
  );
}
