// What the exam tools of the chat share: the past papers on a shelf, and the
// command that a filled-in form becomes.

import { useCallback, useEffect, useState } from "react";

import { shelves, type ShelfPaper, type ShelfPapers } from "../api";

// -- asking for a paper -----------------------------------------------------------

export type PaperStyle = "classical" | "past" | "mixed" | "mcq";

/** The words the server reads each of them from (`split_options`,
 *  src/graphrag/study.py). tests/unit/test_study_commands.py reads this list
 *  and checks that it does. */
export const STYLE_WORDS: Record<PaperStyle, string> = {
  classical: "classical",
  past: "like the past papers",
  mixed: "mixed questions",
  mcq: "multiple choice",
};

export interface PaperForm {
  /** A full paper, or a few problems with no paper round them. */
  kind: "paper" | "problems";
  style: PaperStyle;
  /** The lecturer or course whose papers it follows, "" for all of them. */
  after: string;
  topic: string;
  /** "" goes from easy to hard. */
  difficulty: "" | "easy" | "medium" | "hard";
  /** null leaves it to the past papers. */
  count: number | null;
}

/** How many problems are written when nobody says. */
export const USUAL_PROBLEMS = 3;

/** The form as the command it stands for, so that what is sent can be read,
 *  changed and typed again. */
export function paperCommand(form: PaperForm): string {
  const paper = form.kind === "paper";
  // Problems always say how many: in "/solve Physics 2" the 2 would be read as it.
  const count = form.count ?? (paper ? null : USUAL_PROBLEMS);
  const words = [
    paper && form.after,
    form.topic.replace(/[\s,]+/g, " ").trim(),
    count && `${count} ${paper ? "questions" : count === 1 ? "problem" : "problems"}`,
    form.difficulty,
    paper && STYLE_WORDS[form.style],
  ];
  return `/${paper ? "mock" : "solve"} ${words.filter(Boolean).join(", ")}`.trim();
}

// -- the past papers of a shelf -----------------------------------------------------

const AGAIN_MS = 6000;
// Papers are read after they are uploaded: look again for about a minute.
const TRIES = 10;

/** The past papers read on a shelf, looked at again while some are being read.
 *  `files` is how many documents it has: a new one may be a paper. */
export function usePastPapers(shelfId: string | null, files: number) {
  const [found, setFound] = useState<ShelfPapers | null>(null);
  const [failed, setFailed] = useState(false);
  const [asked, setAsked] = useState(0);

  useEffect(() => {
    let here = true;
    let timer = 0;
    let tries = 0;
    async function look() {
      try {
        const now = await shelves.examPapers(shelfId ?? "default");
        if (!here) return;
        setFound(now);
        setFailed(false);
        if (now.reading || (now.unread > 0 && ++tries < TRIES)) timer = window.setTimeout(look, AGAIN_MS);
      } catch {
        if (here) setFailed(true);
      }
    }
    void look();
    return () => {
      here = false;
      clearTimeout(timer);
    };
  }, [shelfId, files, asked]);

  // Another shelf's papers are not this one's, even for a moment.
  useEffect(() => setFound(null), [shelfId]);

  return { found, failed, lookAgain: useCallback(() => setAsked((n) => n + 1), []) };
}

/** "3 past papers by Dr Haddad and Dr Omar (2021 to 2023)" */
export function describePapers(papers: ShelfPaper[]): string {
  const by = [...new Set(papers.map((p) => p.lecturer).filter(Boolean))];
  const names = by.length > 2 ? `${by.length} lecturers` : by.join(" and ");
  const years = papers.map((p) => parseInt(p.year, 10)).filter((y) => y > 1900).sort((a, b) => a - b);
  const [from, to] = [years[0], years[years.length - 1]];
  return (
    `${papers.length} past ${papers.length === 1 ? "paper" : "papers"}` +
    (names && ` by ${names}`) +
    (from ? ` (${from === to ? from : `${from} to ${to}`})` : "")
  );
}

/** What a new paper can follow: each lecturer and each course, when there is
 *  more than one of them. */
export function followable(papers: ShelfPaper[]): { value: string; label: string }[] {
  const each = (pick: (p: ShelfPaper) => string) => {
    const counted = new Map<string, number>();
    papers.forEach((p) => pick(p) && counted.set(pick(p), (counted.get(pick(p)) ?? 0) + 1));
    return counted.size < 2
      ? []
      : [...counted].map(([name, n]) => ({ value: name, label: `${name} (${n} ${n === 1 ? "paper" : "papers"})` }));
  };
  return [...each((p) => p.lecturer), ...each((p) => p.course)];
}
