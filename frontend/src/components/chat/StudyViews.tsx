import { ChevronLeft, ChevronRight, Download, Table2 } from "lucide-react";
import { useMemo, useState, type KeyboardEvent, type ReactNode } from "react";

import { unfinishedFigure } from "../../lib/figures";
import { deckToText, hideAnswers, parseDeck, parseQuiz, type Deck } from "../../lib/study";
import { Inline, Markdown } from "./Markdown";
import { Practice } from "./Practice";

/** An answer's body: an exam paper or a quiz as a sheet to work on, flashcards
 *  as cards to flip, anything else as Markdown.
 *
 *  A paper arrives question by question and can be worked on from the first
 *  one. Anything else stays Markdown while it is being written, with a quiz's
 *  answers held back. */
export function AnswerBody({
  content,
  live,
  planned,
}: {
  content: string;
  live?: boolean;
  /** How many questions the paper being written will have. */
  planned?: number;
}) {
  const quiz = useMemo(() => parseQuiz(content, live), [content, live]);
  const deck = useMemo(() => (live || quiz ? null : parseDeck(content)), [content, live, quiz]);
  if (quiz && (quiz.paper || !live)) return <Practice quiz={quiz} live={live} total={planned} />;
  if (live) return <Draft content={content} />;
  if (deck) return <DeckView deck={deck} />;
  return <Markdown>{content}</Markdown>;
}

/** An answer as it is being written. */
function Draft({ content }: { content: string }) {
  const figure = unfinishedFigure(content);
  return (
    <>
      <Markdown>{hideAnswers(figure < 0 ? content : content.slice(0, figure))}</Markdown>
      {figure >= 0 && (
        <p className="mt-3 flex items-center gap-2 text-sm text-muted">
          <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" aria-hidden />
          Drawing the figure…
        </p>
      )}
    </>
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
                  <td><Inline>{c.front}</Inline></td>
                  <td>
                    <Inline>{c.back}</Inline>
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
          <p className="tabular text-sm text-muted">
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
