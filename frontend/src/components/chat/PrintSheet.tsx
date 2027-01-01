import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";

import { mapBlanks, paperFacts, type Quiz, type QuizQuestion } from "../../lib/study";
import { Inline, Markdown } from "./Markdown";
import { mathsReady } from "./Maths";

/** A paper the way it is handed out: black on white, with ruled space to write
 *  in, or with the solutions. It is laid out beside the page, out of sight,
 *  until its formulas and fonts are there, and is then the only thing printed
 *  (index.css). */
export function PrintSheet({
  quiz,
  solutions,
  onDone,
}: {
  quiz: Quiz;
  solutions: boolean;
  onDone: () => void;
}) {
  const paper = quiz.paper!;
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    let here = true;
    const title = document.title;
    const ended = () => done.current();
    void ready().then(() => {
      if (!here) return;
      // The name a browser offers when it saves the print as a PDF.
      document.title = solutions ? `${paper.title} (solutions)` : paper.title;
      window.addEventListener("afterprint", ended);
      window.print();
    });
    return () => {
      here = false;
      window.removeEventListener("afterprint", ended);
      document.title = title;
    };
  }, [paper.title, solutions]);

  return createPortal(
    <div className="print-sheet">
      <header>
        <h1 dir="auto">{paper.title}</h1>
        <p>{paperFacts(paper)}</p>
        {solutions ? <p>With worked solutions</p> : <p className="print-name">Name:</p>}
        {paper.instructions && <Markdown>{paper.instructions}</Markdown>}
      </header>
      {quiz.questions.map((q, i) => (
        <section key={i}>
          {q.section && <h2 dir="auto">{q.section}</h2>}
          <div className="print-question">
            <div className="print-heading">
              <h3>Question {q.number}</h3>
              <span>{q.marks}</span>
            </div>
            <Markdown>{mapBlanks(q.prompt, () => "\u00a0").text}</Markdown>
            {q.options.length > 0 && (
              <ul>
                {q.options.map((o) => (
                  <li key={o.letter}>
                    <b>{o.letter}</b> <Inline>{o.text}</Inline>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {solutions ? (
            <div className="print-solution">
              <h4>Solution</h4>
              <Markdown>{q.answer}</Markdown>
            </div>
          ) : (
            Array.from({ length: linesFor(q) }, (_, n) => <div key={n} className="print-line" />)
          )}
        </section>
      ))}
    </div>,
    document.body,
  );
}

/** Ruled lines to write on: more for more marks. */
const linesFor = (q: QuizQuestion) =>
  q.options.length >= 2 ? 0 : Math.min(18, Math.max(3, Math.round((parseFloat(q.marks) || 4) * 1.25)));

const nextFrame = () => new Promise((resolve) => requestAnimationFrame(resolve));

/** Resolves once every formula is set and the fonts they need are in. */
async function ready(): Promise<void> {
  await mathsReady().catch(() => undefined); // printed as it is typed, then
  await nextFrame();
  await nextFrame();
  await document.fonts.ready;
}
