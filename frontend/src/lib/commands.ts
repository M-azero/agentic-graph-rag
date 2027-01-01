// "/" commands in the chat box.
//
// Study commands go to the server, which writes the instructions from its own
// fixed list (src/graphrag/study.py): what follows the command is only the
// topic, plus a few option words it recognises ("10", "hard", "mcq"). Quick
// actions run here, in the page, and never reach the model.

export type CommandKind = "study" | "action";

export interface SlashCommand {
  name: string;
  title: string;
  about: string;
  kind: CommandKind;
  /** What to type after it, shown greyed in the menu. */
  hint?: string;
}

export const COMMANDS: SlashCommand[] = [
  { name: "quiz", title: "Quiz", kind: "study", hint: "topic, then e.g. 10 hard mcq",
    about: "Questions to test yourself, answers hidden until you look" },
  { name: "test", title: "Practice test", kind: "study", hint: "topic, then e.g. 6 questions hard",
    about: "A full written test with marks and worked solutions" },
  { name: "solve", title: "Problems to solve", kind: "study", hint: "topic, then e.g. 4 problems",
    about: "Written problems with circuits, tables and graphs, worked step by step" },
  { name: "mark", title: "Mark my answers", kind: "study", hint: "Q1: your answer with its steps",
    about: "Your answers marked step by step, and what to revise" },
  { name: "flashcards", title: "Flashcards", kind: "study", hint: "topic, then e.g. 20",
    about: "Cards to flip, and a file for Anki or Quizlet" },
  { name: "summary", title: "Summary", kind: "study", hint: "topic or document",
    about: "Key points, key terms and check questions" },
  { name: "explain", title: "Explain", kind: "study", hint: "an idea, then e.g. simple",
    about: "One idea explained, with an example and the sources" },
  { name: "plan", title: "Study plan", kind: "study", hint: "e.g. 7 days pass the final",
    about: "A day-by-day plan through the shelf" },
  { name: "exam", title: "Exam patterns", kind: "study", hint: "lecturer or course",
    about: "What the past papers ask, lecturer by lecturer" },
  { name: "predict", title: "Predict questions", kind: "study", hint: "lecturer or course",
    about: "The questions most likely next time, and why" },
  { name: "mock", title: "New exam paper", kind: "study", hint: "lecturer or topic, then e.g. 6 questions hard",
    about: "A complete new paper modelled on the past ones, with worked solutions" },
  { name: "new", title: "New chat", kind: "action", about: "Start a new conversation" },
  { name: "shelf", title: "Switch shelf", kind: "action", hint: "shelf name",
    about: "Ask a different shelf" },
  { name: "docs", title: "Documents", kind: "action", about: "Show this shelf's documents" },
  { name: "web", title: "Web search", kind: "action", hint: "on or off",
    about: "Turn web search on or off for this shelf" },
  { name: "mode", title: "Answer mode", kind: "action", hint: "mode name",
    about: "Change how answers are written" },
  { name: "help", title: "Help", kind: "action", about: "Every command" },
];

const BY_NAME = new Map(COMMANDS.map((c) => [c.name, c]));

/** The commands whose names start with what follows the "/", or null when
 *  the text is not a command being typed (no leading "/", or a space after
 *  the name already). */
export function matching(text: string): SlashCommand[] | null {
  const m = /^\/([a-z]*)$/i.exec(text);
  if (!m) return null;
  const typed = m[1].toLowerCase();
  return COMMANDS.filter((c) => c.name.startsWith(typed));
}

/** "/quiz photosynthesis 10" -> the command and "photosynthesis 10". */
export function parseCommand(text: string): { command: SlashCommand; rest: string } | null {
  const m = /^\/([a-z]+)(?:\s+([\s\S]*))?$/i.exec(text.trim());
  if (!m) return null;
  const command = BY_NAME.get(m[1].toLowerCase());
  return command ? { command, rest: (m[2] ?? "").trim() } : null;
}
