// Reading study answers back out of Markdown, so the chat can show them as
// something to work with. The server asks for a fixed layout
// (src/graphrag/study.py):
//
//   ### Q1 · Multiple choice · 2 marks
//   The question.
//   A) ...
//   B) ...
//   > **Answer:** B. Why. [source: notes.pdf]
//
// and flashcards as one table with the columns Front | Back | Source.
// Anything that does not parse is shown as the Markdown it is.

export interface QuizOption {
  letter: string;
  text: string;
}

export interface QuizQuestion {
  number: string;
  /** "Multiple choice", "True or false"… as written in the heading. */
  kind: string;
  marks: string;
  /** The question itself, as Markdown, without its options. */
  prompt: string;
  options: QuizOption[];
  /** The answer line, as Markdown, without the "Answer:" label. */
  answer: string;
  /** The option letter the answer names, when it names one. */
  correct: string | null;
  /** What sits between this answer and the next question (a section
   *  heading in a practice test), as Markdown. */
  tail: string;
}

export interface Quiz {
  before: string;
  questions: QuizQuestion[];
  after: string;
}

const HEADING = /^#{2,4}\s*Q(\d+[a-z]?)\b\s*(?:[·.:\-–—|]\s*)?(.*)$/i;
const ANSWER = /^>\s*\*\*\s*(?:Answer|Model answer|Marking scheme)\s*:?\s*\*\*\s*:?\s*(.*)$/i;
const OPTION = /^\s*(?:[-*]\s*)?\(?([A-H])[).:]\s+(.+)$/;

/** The option letter an answer starts with: "B.", "B)", "(B)", "**B**",
 *  "Option B". A bare capital followed by a space is not one: "A cell…" is
 *  a sentence. "True" or "False" name the option with that text. */
export function answerLetter(answer: string, options: QuizOption[] = []): string | null {
  const text = answer.trim();
  const bold = /^\*\*\s*(?:option\s+)?\(?([A-H])\)?[).:]?\s*\*\*/i.exec(text);
  if (bold) return bold[1].toUpperCase();
  const head = text.replace(/\*\*/g, "").slice(0, 24);
  const marked = /^\(?([A-H])(?:[).:,]|$)/.exec(head) ?? /^option\s+([A-H])\b/i.exec(head);
  if (marked) return marked[1].toUpperCase();
  const word = /^(true|false)\b/i.exec(head);
  if (word) {
    const hit = options.find((o) => o.text.replace(/[*.]/g, "").trim().toLowerCase() === word[1].toLowerCase());
    return hit ? hit.letter : null;
  }
  return null;
}

function splitHeading(rest: string): { kind: string; marks: string } {
  const parts = rest
    .split(/\s*[·|]\s*/)
    .map((p) => p.trim())
    .filter(Boolean);
  const marksAt = parts.findIndex((p) => /\bmarks?\b|\bpoints?\b|^\[?\d+\]?$/i.test(p));
  const marks = marksAt >= 0 ? parts.splice(marksAt, 1)[0] : "";
  return { kind: parts.join(" · "), marks };
}

/** A quiz in the server's layout, or null when the text is not one (fewer
 *  than two questions, or questions without answers). */
export function parseQuiz(markdown: string): Quiz | null {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const starts: number[] = [];
  lines.forEach((line, i) => {
    if (HEADING.test(line)) starts.push(i);
  });
  if (starts.length < 2) return null;

  const questions: QuizQuestion[] = [];
  let afterStart = lines.length;
  for (let k = 0; k < starts.length; k++) {
    const from = starts[k];
    const to = k + 1 < starts.length ? starts[k + 1] : lines.length;
    const [, number, rest] = HEADING.exec(lines[from])!;
    const body = lines.slice(from + 1, to);
    const answerAt = body.findIndex((l) => ANSWER.test(l));
    if (answerAt < 0) return null;
    // The answer may run over more than one quoted line.
    let answerEnd = answerAt + 1;
    while (answerEnd < body.length && /^>/.test(body[answerEnd])) answerEnd++;
    const answer = [
      ANSWER.exec(body[answerAt])![1],
      ...body.slice(answerAt + 1, answerEnd).map((l) => l.replace(/^>\s?/, "")),
    ]
      .join("\n")
      .trim();
    const options: QuizOption[] = [];
    const prompt: string[] = [];
    for (const line of body.slice(0, answerAt)) {
      const m = OPTION.exec(line);
      if (m) options.push({ letter: m[1].toUpperCase(), text: m[2].trim() });
      else prompt.push(line);
    }
    // What follows the last answer (the "reply with your answers" line) is
    // the quiz's ending, not part of the last question.
    const last = k === starts.length - 1;
    if (last) afterStart = from + 1 + answerEnd;
    const tail = last ? "" : body.slice(answerEnd).join("\n").trim();
    const { kind, marks } = splitHeading(rest);
    questions.push({
      number,
      kind,
      marks,
      prompt: prompt.join("\n").trim(),
      options,
      answer,
      correct: options.length >= 2 ? answerLetter(answer, options) : null,
      tail,
    });
  }
  return {
    before: lines.slice(0, starts[0]).join("\n").trim(),
    questions,
    after: lines.slice(afterStart).join("\n").trim(),
  };
}

/** While an answer is still being written, hide the answer lines of a quiz
 *  so they are not read before the question is. */
export function hideAnswers(markdown: string): string {
  if (!/^#{2,4}\s*Q\d/im.test(markdown)) return markdown;
  return markdown.replace(/^>\s*\*\*\s*(?:Answer|Model answer|Marking scheme)\b.*(?:\n>.*)*$/gim, "");
}

// -- flashcards ---------------------------------------------------------------

export interface Flashcard {
  front: string;
  back: string;
  source: string;
}

export interface Deck {
  before: string;
  cards: Flashcard[];
  after: string;
}

function cells(row: string): string[] {
  let text = row.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|")) text = text.slice(0, -1);
  // A pipe inside a cell is written \| in Markdown.
  return text.split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, "|").trim());
}

/** Flashcards: a table whose header is Front | Back (| Source). Null when
 *  the text has no such table, or it has fewer than two cards. */
export function parseDeck(markdown: string): Deck | null {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const head = lines.findIndex((l) => {
    if (!l.trim().startsWith("|")) return false;
    const names = cells(l).map((c) => c.replace(/\*/g, "").toLowerCase());
    return names[0] === "front" && names[1] === "back";
  });
  if (head < 0 || !/^\s*\|?\s*:?-{2,}/.test(lines[head + 1] ?? "")) return null;
  const names = cells(lines[head]).map((c) => c.replace(/\*/g, "").toLowerCase());
  const sourceAt = names.indexOf("source");
  const cards: Flashcard[] = [];
  let end = head + 2;
  for (; end < lines.length && lines[end].trim().startsWith("|"); end++) {
    const row = cells(lines[end]);
    if (!row[0] || !row[1]) continue;
    cards.push({ front: row[0], back: row[1], source: sourceAt >= 0 ? row[sourceAt] ?? "" : "" });
  }
  if (cards.length < 2) return null;
  return {
    before: lines.slice(0, head).join("\n").trim(),
    cards,
    after: lines.slice(end).join("\n").trim(),
  };
}

/** Tab-separated front and back, one card a line: what Anki and Quizlet both
 *  import. Formatting and citations are dropped. */
export function deckToText(cards: Flashcard[]): string {
  const plain = (s: string) =>
    s
      .replace(/\[source:[^\]]*\]/gi, "")
      .replace(/<br\s*\/?>/gi, " ")
      .replace(/[*_`]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  return cards.map((c) => `${plain(c.front)}\t${plain(c.back)}`).join("\n") + "\n";
}
