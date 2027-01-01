// Reading study answers back out of Markdown, so the chat can show them as
// something to work with. The server asks for a fixed layout
// (src/graphrag/study.py, src/graphrag/exams/layout.py):
//
//   ### Q1 · Multiple choice · 2 marks
//   The question.
//   A) ...
//   B) ...
//   > **Answer:** B. Why. [source: notes.pdf]
//
// An exam paper, or a set of problems, is the same under a heading of its own:
//
//   # Circuits: mock exam
//   **Time allowed:** 110 minutes · **Total marks:** 60 · **Questions:** 5
//
// and flashcards are one table with the columns Front | Back | Source.
// Anything that does not parse is shown as the Markdown it is.

import { markAnswer, readMark } from "./marks";

export interface QuizOption {
  letter: string;
  text: string;
}

export interface QuizQuestion {
  number: string;
  /** "Multiple choice", "Circuit"… as written in the heading. */
  kind: string;
  marks: string;
  /** The heading of the section it opens, in an exam paper. */
  section: string;
  /** The question itself, as Markdown, without its options. */
  prompt: string;
  options: QuizOption[];
  /** The answer or the worked solution, as Markdown, without its label. */
  answer: string;
  /** The option letter the answer names, when it names one. */
  correct: string | null;
  /** What sits between this answer and the next question, as Markdown. */
  tail: string;
}

/** The top of an exam paper or of a set of problems. */
export interface PaperHead {
  title: string;
  /** "110 minutes" */
  time: string;
  /** "60", once every question is written. */
  marks: string;
  count: string;
  /** "3 past papers by Dr Haddad (2021 to 2023)" */
  modelled: string;
  instructions: string;
}

export interface Quiz {
  /** Given for a paper: it is sat first, and marked when the student says so.
   *  A quiz without one checks each answer as it is picked. */
  paper: PaperHead | null;
  before: string;
  questions: QuizQuestion[];
  after: string;
}

const HEADING = /^#{2,4}\s*Q(\d+[a-z]?)\b\s*(?:[·.:\-–—|]\s*)?(.*)$/i;
const ANSWER = /^>\s*\*\*\s*(?:Answer|Model answer|Marking scheme)\s*:?\s*\*\*\s*:?\s*(.*)$/i;
const OPTION = /^\s*(?:[-*]\s*)?\(?([A-H])[).:]\s+(.+)$/;
const SECTION = /^##\s+(.+)$/;
const TIME = /\*\*(?:Time allowed|Suggested time):\*\*\s*([^·\n]+)/i;

/** The option letter an answer starts with: "B.", "B)", "(B)", "**B**",
 *  "Option B". A bare capital followed by a space is not one: "A cell…" is
 *  a sentence, and neither is the first of several: "C, A, B" is an order.
 *  "True" or "False" name the option with that text. */
export function answerLetter(answer: string, options: QuizOption[] = []): string | null {
  const text = answer.trim();
  if (/^[*(\s]*[A-H]\)?(?:\s*(?:,|→|->|>|and|then)\s*\(?[A-H]\b|(?:\s*[-–]\s*[A-H]\b){2})/.test(text)) return null;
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

/** Which lines are inside a code block, its fences included: a "#" there is a
 *  comment and an "A)" is code. */
function codeLines(lines: string[]): boolean[] {
  let fence = "";
  return lines.map((line) => {
    const mark = /^[\s>]*(`{3,}|~{3,})/.exec(line)?.[1];
    if (!mark) return fence !== "";
    if (!fence) fence = mark;
    else if (mark[0] === fence[0] && mark.length >= fence.length) fence = "";
    return true;
  });
}

/** A quiz or a paper in the server's layout, or null when the text is neither.
 *  While a paper is being written (`live`), the questions it has so far. */
export function parseQuiz(markdown: string, live = false): Quiz | null {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const code = codeLines(lines);
  const starts = lines.flatMap((line, i) => (!code[i] && HEADING.test(line) ? [i] : []));
  const before = lines.slice(0, starts[0] ?? lines.length).join("\n");
  const time = TIME.exec(before);
  if (starts.length === 0 && !(live && time)) return null;

  const questions: QuizQuestion[] = [];
  let afterStart = lines.length;
  let section = time ? sectionIn(before) : "";
  for (let k = 0; k < starts.length; k++) {
    const from = starts[k];
    const last = k === starts.length - 1;
    const to = last ? lines.length : starts[k + 1];
    const [, number, rest] = HEADING.exec(lines[from])!;
    const body = lines.slice(from + 1, to);
    const answerAt = body.findIndex((l) => ANSWER.test(l));
    if (answerAt < 0) {
      if (live && last) break; // still being written
      return null;
    }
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
    body.slice(0, answerAt).forEach((line, i) => {
      const m = code[from + 1 + i] ? null : OPTION.exec(line);
      if (m) options.push({ letter: m[1].toUpperCase(), text: m[2].trim() });
      else prompt.push(line);
    });
    // What follows the last answer (the "reply with your answers" line) is
    // the quiz's ending, not part of the last question.
    if (last) afterStart = from + 1 + answerEnd;
    const between = last ? "" : body.slice(answerEnd).join("\n").trim();
    const { kind, marks } = splitHeading(rest);
    questions.push({
      number,
      kind,
      marks,
      section,
      prompt: prompt.join("\n").trim(),
      options,
      answer,
      correct: options.length >= 2 ? answerLetter(answer, options) : null,
      tail: time ? "" : between,
    });
    section = time ? sectionIn(between) : "";
  }
  return {
    paper: time ? paperHead(before, time[1].trim()) : null,
    before: before.trim(),
    questions,
    after: lines.slice(afterStart).join("\n").trim(),
  };
}

/** An answer to start reading at its top, not to follow to its end: a sheet to
 *  work on, or the marks for one. */
export const readFromTop = (text: string) =>
  TIME.test(text) || /^#{2,4}\s*Q\d/im.test(text) || /^# [\d.]+ of [\d.]+ marks/m.test(text);

const sectionIn = (text: string) =>
  text.split("\n").map((l) => SECTION.exec(l)?.[1].trim()).filter(Boolean).pop() ?? "";

function paperHead(text: string, time: string): PaperHead {
  const fact = (name: string) => new RegExp(`\\*\\*${name}:\\*\\*\\s*([^·\\n]+)`, "i").exec(text)?.[1].trim() ?? "";
  return {
    title: /^#\s+(.+)$/m.exec(text)?.[1].trim() ?? "Practice questions",
    time,
    marks: fact("Total marks"),
    count: fact("Questions"),
    modelled: fact("Modelled on").replace(/\s*\[source:[^\]]*\]/i, ""),
    instructions: text
      .split("\n")
      .filter((l) => !/^#{1,2}\s|^\*\*(?:Time allowed|Suggested time|Modelled on):\*\*/i.test(l))
      .join("\n")
      .trim(),
  };
}

/** "110 minutes · 60 marks · 5 questions" */
export function paperFacts({ time, marks, count }: PaperHead): string {
  const many = (n: string, what: string) => n && `${n} ${what}${n === "1" ? "" : "s"}`;
  return [time, many(marks, "mark"), many(count, "question")].filter(Boolean).join(" · ");
}

/** The first words of a question, up to a formula: enough to quote it by. */
export function firstWords(q: QuizQuestion): string {
  const line = q.prompt.split("\n").find((l) => /[\p{L}\d]/u.test(l) && !/^\s*[|`#]/.test(l)) ?? "";
  const words = line.split(/\$|\\[([]/)[0].replace(/["“”*`]/g, "").trim();
  return words.length > 80 ? words.slice(0, 80).replace(/\s+\S*$/, "") : words;
}

/** What a message calls these questions: the title, or the first words of the
 *  first one. The server finds them in the conversation by it
 *  (`named_in`, src/graphrag/exams/layout.py). */
export function quizName(quiz: Quiz): string {
  const title = quiz.paper?.title ?? /^#\s+(.+)$/m.exec(quiz.before)?.[1];
  return title ? title.replace(/["“”]/g, "").trim() : quiz.questions[0] ? firstWords(quiz.questions[0]) : "";
}

// -- tables to fill in ----------------------------------------------------------

const EMPTY = /^(?:\?+|…|\.{2,}|_{2,})?$/;

/** A question's tables with their empty cells ("?", "___" or nothing) each
 *  replaced by what `cell` gives: a place to write, or what was written. */
export function mapBlanks(
  prompt: string,
  cell: (index: number) => string,
): { text: string; tables: string; count: number } {
  const lines = prompt.split("\n");
  const code = codeLines(lines);
  const tables: string[] = [];
  let count = 0;
  let inBody = false;
  const text = lines.map((line, i) => {
    if (code[i] || !/^\s*\|/.test(line)) {
      inBody = false;
      return line;
    }
    let row = line;
    if (/^[\s|:-]+$/.test(line) && line.includes("--")) inBody = true;
    else if (inBody) {
      const cells = line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/);
      row = `|${cells
        .map((c) => (EMPTY.test(c.trim().replace(/^[*$]+|[*$]+$/g, "")) ? ` ${cell(count++)} ` : c))
        .join("|")}|`;
    }
    tables.push(row);
    return row;
  });
  return { text: text.join("\n"), tables: tables.join("\n"), count };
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
 *  import. Formatting and citations are dropped; a formula is written the way
 *  Anki draws it. */
export function deckToText(cards: Flashcard[]): string {
  const plain = (s: string) =>
    markAnswer(s.replace(/\[source:[^\]]*\]/gi, "").replace(/<br\s*\/?>/gi, " "))
      .split(/(`[^`]+`)/)
      .map((piece) => {
        const mark = piece[0] === "`" ? readMark(piece.slice(1, -1)) : null;
        return mark?.kind === "maths" ? `\\(${mark.tex}\\)` : piece.replace(/[*_`]/g, "");
      })
      .join("")
      .replace(/\s+/g, " ")
      .trim();
  return cards.map((c) => `${plain(c.front)}\t${plain(c.back)}`).join("\n") + "\n";
}
