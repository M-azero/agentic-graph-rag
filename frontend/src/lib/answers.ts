// What a student has written under the questions of a paper.
//
// An exam takes an hour or two, and a page gets closed or reloaded in that
// time. So every answer is kept in this browser as it is typed, filed under
// its question, and cleared when the person signs out.

import { useCallback, useRef, useState } from "react";

import { mapBlanks, type QuizQuestion } from "./study";

export interface Draft {
  /** The option chosen, for a question with options. */
  pick: string;
  text: string;
  /** What is written in the empty cells of its tables. */
  cells: Record<number, string>;
}

const BLANK: Draft = { pick: "", text: "", cells: {} };
const PREFIX = "graphrag_answer:";
const OWNER = "graphrag_answers_of";
const KEEP_DAYS = 90;

/** A name for a question made from its words (FNV-1a). */
function nameOf(q: QuizQuestion): string {
  let hash = 0x811c9dc5;
  for (const c of q.prompt + q.options.map((o) => o.text).join("")) {
    hash = Math.imul(hash ^ c.codePointAt(0)!, 0x01000193);
  }
  return PREFIX + (hash >>> 0).toString(36);
}

function kept(name: string): Draft {
  try {
    return { ...BLANK, ...JSON.parse(localStorage.getItem(name) ?? "{}") };
  } catch {
    return BLANK;
  }
}

function keep(name: string, draft: Draft): void {
  try {
    if (isEmpty(draft)) localStorage.removeItem(name);
    else localStorage.setItem(name, JSON.stringify({ ...draft, at: Date.now() }));
  } catch {
    // Storage full or turned off: the answer still stands on the page.
  }
}

/** The answers on one sheet: what each question has, how to change it, and how
 *  to clear it. */
export function useAnswers(): [
  (q: QuizQuestion) => Draft,
  (q: QuizQuestion, change: Partial<Draft>) => void,
  (q: QuizQuestion) => void,
] {
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  // Read from the browser once each: the same draft stays the same object.
  const found = useRef(new Map<string, Draft>());
  const read = useCallback((q: QuizQuestion) => {
    const name = nameOf(q);
    const draft = drafts[name] ?? found.current.get(name) ?? kept(name);
    found.current.set(name, draft);
    return draft;
  }, [drafts]);
  const change = useCallback((q: QuizQuestion, patch: Partial<Draft>) => {
    const name = nameOf(q);
    setDrafts((all) => {
      const draft = { ...(all[name] ?? kept(name)), ...patch };
      keep(name, draft);
      return { ...all, [name]: draft };
    });
  }, []);
  const clear = useCallback((q: QuizQuestion) => change(q, BLANK), [change]);
  return [read, change, clear];
}

const isEmpty = (d: Draft) =>
  !d.pick && !d.text.trim() && !Object.values(d.cells).some((v) => v.trim());

/** An answer the way it is sent to be marked, "" when there is none. */
export function written(q: QuizQuestion, draft: Draft): string {
  if (isEmpty(draft)) return "";
  const filled = Object.values(draft.cells).some((v) => v.trim());
  const tables = filled
    ? mapBlanks(q.prompt, (i) => (draft.cells[i] ?? "").replace(/\|/g, "/").trim()).tables
    : "";
  return [draft.pick, tables, draft.text.trim()].filter(Boolean).join("\n");
}

/** Called for whoever is signed in. Answers somebody else left in this browser
 *  are forgotten, and so are old ones. */
export function answersOf(userId: string): void {
  try {
    const same = localStorage.getItem(OWNER) === userId;
    forgetAnswers(same ? KEEP_DAYS : 0);
    localStorage.setItem(OWNER, userId);
  } catch {
    // As above.
  }
}

/** Forget the answers older than so many days: all of them, unless told. */
export function forgetAnswers(olderThanDays = 0): void {
  try {
    const before = Date.now() - olderThanDays * 86_400_000;
    for (const name of Object.keys(localStorage)) {
      if (!name.startsWith(PREFIX)) continue;
      const at = (JSON.parse(localStorage.getItem(name) ?? "{}") as { at?: number }).at ?? 0;
      if (at <= before) localStorage.removeItem(name);
    }
  } catch {
    // Nothing that can be done about a browser that hides its storage.
  }
}
