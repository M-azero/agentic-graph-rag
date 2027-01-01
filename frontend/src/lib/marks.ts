// What an answer holds that Markdown has no word for: formulas, which Markdown
// would spoil (it eats their backslashes and reads their underscores as
// emphasis), and citations, which are stored file paths to a reader. Before
// the Markdown is read, each is put into a code span, whose text nothing else
// touches, behind a private character that says what it is. The code spans of
// components/chat/Markdown.tsx then draw it. The empty cells of a table to fill
// in are marked the same way.

const MARK = "\uE000";

export type Mark =
  | { kind: "maths"; tex: string; display: boolean }
  | { kind: "source"; name: string }
  | { kind: "blank"; index: number };

/** What a marked code span holds, or null for real code. */
export function readMark(code: string): Mark | null {
  if (code[0] !== MARK) return null;
  const rest = code.slice(2);
  if (code[1] === "s") return { kind: "source", name: rest };
  if (code[1] === "b") return { kind: "blank", index: Number(rest) };
  return { kind: "maths", tex: rest, display: code[1] === "d" };
}

/** An empty cell, to be drawn as a place to write. */
export const blankMark = (index: number) => `\`${MARK}b${index}\``;

// What to look for, in this order. Models write LaTeX as $…$, $$…$$, \(…\) and
// \[…\]. SOME is any text that does not run over an empty line.
const PIECES = new RegExp(
  [
    /(`+)(?!`)SOME(?<!`)\1(?!`)/, // code: a dollar in it is code
    /\[source:\s*([^\]\n]{1,220})\]/,
    /\\\[(SOME)\\\]/,
    /\\\((SOME)\\\)/,
    /\\\$/, // an escaped dollar is only a dollar
    /\$\$(SOME)\$\$/,
    /\$(?!\s)((?:\\.|[^$\\\n])+?)(?<!\s)\$(?!\d)/, // not before a digit: "$5-$10"
    // "$ \frac{1}{2} $", with spaces inside: no price has a command in it.
    /\$((?=[^$\n]*\\[A-Za-z])(?:\\[^()[\]\n]|[^$\\\n])+?)\$(?!\d)/,
  ]
    .map((r) => r.source.replace("SOME", /(?:(?!\n[ \t>]*\n)[\s\S])+?/.source))
    .join("|"),
  "g",
);

const FENCE = /^[ \t>]*(`{3,}|~{3,})/;

export function markAnswer(markdown: string): string {
  if (!/\$|\\[([]|\[source:/.test(markdown)) return markdown;
  const out: string[] = [];
  let prose: string[] = [];
  let fence = "";
  const flush = () => {
    if (prose.length > 0) out.push(markProse(prose.join("\n")));
    prose = [];
  };
  for (const line of markdown.split("\n")) {
    const ticks = FENCE.exec(line)?.[1];
    if (fence) {
      out.push(line);
      if (ticks && ticks[0] === fence[0] && ticks.length >= fence.length) fence = "";
    } else if (ticks) {
      flush();
      out.push(line);
      fence = ticks;
    } else prose.push(line);
  }
  flush();
  return out.join("\n");
}

function markProse(text: string): string {
  return text.replace(PIECES, (whole, ...found) => {
    const [ticks, source, bracket, paren, dollars, dollar, spaced] = found;
    const at = found[7] as number;
    if (source !== undefined) return citation(source) ?? whole;
    if (ticks || whole === "\\$") return whole;
    if (dollar !== undefined && !isFormula(dollar)) return whole;
    // On one line, without the quote marks a formula in a solution carries.
    const tex = String(bracket ?? paren ?? dollars ?? dollar ?? spaced)
      .replace(/\n[ \t]*(?:>[ \t]?)*/g, " ")
      .trim();
    if (!tex || tex.includes("`")) return whole;
    const before = text.slice(text.lastIndexOf("\n", at - 1) + 1, at);
    const alone = bracket !== undefined || (dollars !== undefined && /^[ \t>]*$/.test(before));
    // A bare pipe would end the table cell the formula is in.
    const safe = /^[ \t>]*\|/.test(before) ? tex.replace(/\\?\|/g, "\\|") : tex;
    return `\`${MARK}${alone ? "d" : "i"}${safe}\``;
  });
}

/** True for what stands between two dollar signs when it is a formula, and not
 *  the words between two prices. */
function isFormula(text: string): boolean {
  if (/[\\^_={}<>|]/.test(text)) return true;
  // "x", "2x + 3", "n - 1": no run of ordinary words.
  return text.length <= 40 && !/[A-Za-z]{4,}|[A-Za-z]{2,}\s+[A-Za-z]{2,}/.test(text);
}

/** "[source: data/uploads/1a2b3c4d_Lecture 1.pdf]" is a file's name to its
 *  reader. What an outside tool found says so in words, so that it is seen at
 *  a glance not to come from the reader's own documents. */
function citation(source: string): string | null {
  const outside = /^EXT:(\S+)\s*$/.exec(source);
  if (outside) return outside[1].toLowerCase() === "web" ? "[from the web]" : `[from ${outside[1]}]`;
  const name = source.trim() === "exam-papers" ? "past papers" : fileName(source.trim());
  return name.includes("`") || name.includes("|") ? null : `\`${MARK}s${name}\``;
}

export function fileName(path: string): string {
  const base = path.split(/[\\/]/).pop() ?? path;
  // Uploads are stored as "<8-hex id>_<original name>"; the id is noise here.
  return base.replace(/^[0-9a-f]{8}_/, "");
}
