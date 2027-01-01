import clsx from "clsx";
import { ChartNoAxesColumn, FilePlus2, Sparkles, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";

import { shelves as shelvesApi, type ShelfInfo } from "../../api";
import {
  describePapers,
  followable,
  paperCommand,
  USUAL_PROBLEMS,
  usePastPapers,
  type PaperForm,
  type PaperStyle,
} from "../../lib/exam";
import { Alert, Button, Field, Input, Select, Skeleton } from "../ui";

type PastPapers = ReturnType<typeof usePastPapers>;

// -- the form ---------------------------------------------------------------------

const STYLES: { id: PaperStyle; title: string; about: string }[] = [
  { id: "classical", title: "Written problems", about: "Circuits, tables, graphs, worked by steps" },
  { id: "past", title: "Like the past papers", about: "The same mix your lecturer gives" },
  { id: "mixed", title: "A bit of everything", about: "Problems, short answers, some choices" },
  { id: "mcq", title: "Multiple choice only", about: "Quick to do and quick to check" },
];

const START: PaperForm = { kind: "paper", style: "classical", after: "", topic: "", difficulty: "", count: null };

/** Everything a new exam can be asked for, in one form. It writes the command
 *  that the "/" menu would (`paperCommand`). */
function PaperFormFields({
  past,
  busy,
  onSend,
  autoFocus,
}: {
  past: PastPapers;
  busy: boolean;
  onSend: (text: string) => void;
  autoFocus?: boolean;
}) {
  const id = useId();
  const [form, setForm] = useState(START);
  const set = (patch: Partial<PaperForm>) => setForm((f) => ({ ...f, ...patch }));
  const papers = past.found?.papers ?? [];
  const sources = followable(papers);
  const paper = form.kind === "paper";

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!busy) onSend(paperCommand(form));
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <Choices
        legend="What to make"
        name={`${id}-kind`}
        value={form.kind}
        autoFocus={autoFocus}
        onChange={(kind) => set({ kind, count: null })}
        options={[
          { id: "paper", title: "A full exam paper", about: "With sections, marks and a time limit" },
          { id: "problems", title: "A few problems", about: "On one topic, to practise solving" },
        ]}
      />
      {paper && (
        <Choices
          legend="Type of questions"
          name={`${id}-style`}
          value={form.style}
          onChange={(style) => set({ style })}
          options={STYLES.filter((s) => s.id !== "past" || papers.length > 0)}
        />
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <div className={clsx(!(paper && sources.length > 0) && "sm:col-span-2")}>
          <Field label="Topic" htmlFor={`${id}-topic`}>
            <Input
              id={`${id}-topic`}
              value={form.topic}
              dir="auto"
              maxLength={120}
              placeholder="Leave empty for the whole course"
              onChange={(e) => set({ topic: e.target.value })}
            />
          </Field>
        </div>
        {paper && sources.length > 0 && (
          <Field label="Follow the papers of" htmlFor={`${id}-after`}>
            <Select id={`${id}-after`} value={form.after} onChange={(e) => set({ after: e.target.value })}>
              <option value="">Everyone ({papers.length} papers)</option>
              {sources.map((s) => (
                <option key={s.value} value={s.value}>{s.label}</option>
              ))}
            </Select>
          </Field>
        )}
        <Field label="Difficulty" htmlFor={`${id}-difficulty`}>
          <Select
            id={`${id}-difficulty`}
            value={form.difficulty}
            onChange={(e) => set({ difficulty: e.target.value as PaperForm["difficulty"] })}
          >
            <option value="">From easy to hard</option>
            <option value="easy">Easy</option>
            <option value="medium">Medium</option>
            <option value="hard">Hard</option>
          </Select>
        </Field>
        <Field label={paper ? "Questions" : "Problems"} htmlFor={`${id}-count`}>
          <Select
            id={`${id}-count`}
            value={form.count ?? (paper ? "" : USUAL_PROBLEMS)}
            onChange={(e) => set({ count: Number(e.target.value) || null })}
          >
            {paper && (
              <option value="">{papers.length > 0 ? "As many as the past papers" : "The usual number"}</option>
            )}
            {(paper ? [3, 5, 8, 10, 15, 20] : [1, 2, 3, 5, 8]).map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </Select>
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5">
        <Button type="submit" variant="primary" disabled={busy}>
          {paper ? "Write the exam paper" : "Write the problems"}
        </Button>
        <p className="min-w-0 flex-1 basis-56 text-sm text-muted">
          {busy
            ? "Wait for the answer that is being written."
            : paper && form.style === "mcq"
              ? "Takes about a minute. Two questions use about as much of your allowance as one chat answer."
              : "Takes one to three minutes. A written question uses about as much of your allowance as two chat answers."}
        </p>
      </div>
    </form>
  );
}

function Choices<T extends string>({
  legend,
  name,
  value,
  options,
  onChange,
  autoFocus,
}: {
  legend: string;
  name: string;
  value: T;
  options: { id: T; title: string; about: string }[];
  onChange: (value: T) => void;
  autoFocus?: boolean;
}) {
  return (
    <fieldset>
      <legend className="mb-1.5 text-sm font-medium text-body">{legend}</legend>
      <div className={clsx("grid gap-2", options.length === 3 ? "sm:grid-cols-3" : "sm:grid-cols-2")}>
        {options.map((o) => (
          <label
            key={o.id}
            className={clsx(
              "flex cursor-pointer items-baseline gap-2.5 rounded-md border px-3 py-2.5 transition-colors",
              o.id === value ? "border-star/60 bg-line/[0.06]" : "border-line/15 hover:border-line/35",
            )}
          >
            <input
              type="radio"
              name={name}
              checked={o.id === value}
              autoFocus={autoFocus && o.id === value}
              onChange={() => onChange(o.id)}
              className="h-3.5 w-3.5 shrink-0 translate-y-0.5 cursor-pointer accent-[rgb(var(--star))]"
            />
            <span className="min-w-0">
              <span className="block text-sm font-medium text-strong">{o.title}</span>
              <span className="block text-sm text-muted">{o.about}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

// -- an empty chat in exam mode ------------------------------------------------------

/** What an exam shelf opens with: what it knows of the past papers, and the
 *  form for a new one. */
export function ExamStart({
  shelf,
  busy,
  onSend,
  onAddDocuments,
  onShelfChanged,
}: {
  shelf: ShelfInfo | null;
  busy: boolean;
  onSend: (text: string) => void;
  onAddDocuments: () => void;
  onShelfChanged: () => void;
}) {
  const past = usePastPapers(shelf?.id ?? null, shelf?.files ?? 0);
  return (
    <div className="flex animate-develop flex-col gap-4">
      <header>
        <h1 className="display text-3xl">Prepare for your exam</h1>
        <p className="mt-2 text-body">
          Get a new paper written from {shelf?.name ?? "your documents"}, solve it here or on paper,
          and have every step marked.
        </p>
      </header>
      {shelf?.files === 0 ? (
        <section className="plate p-4 sm:p-5">
          <h2 className="text-base font-semibold text-strong">Add your documents first</h2>
          <p className="mb-4 mt-1 max-w-[68ch] text-body">
            An exam is written from your lecture notes, books and past papers, and this shelf has none
            yet. With past papers on it, new exams follow your lecturer's style.
          </p>
          <Button variant="primary" onClick={onAddDocuments}>Add documents</Button>
        </section>
      ) : (
        <>
          <PapersLine shelf={shelf} past={past} onAddDocuments={onAddDocuments} onShelfChanged={onShelfChanged} />
          <section className="plate p-4 sm:p-5" aria-label="New exam">
            <PaperFormFields past={past} busy={busy} onSend={onSend} />
          </section>
        </>
      )}
      {(past.found?.papers.length ?? 0) > 0 && (
        <section>
          <h2 className="text-base font-semibold text-strong">From the past papers</h2>
          <ul className="mt-2 flex flex-col">
            {FROM_PAPERS.map((tool) => (
              <li key={tool.command} className="border-t border-line/10 first:border-t-0">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onSend(tool.command)}
                  className="group flex w-full items-baseline gap-3 py-3 text-left disabled:opacity-45"
                >
                  <tool.icon className="h-4 w-4 shrink-0 translate-y-0.5 text-muted transition-colors group-hover:text-strong" />
                  <span className="min-w-0">
                    <span className="block font-medium text-strong underline-offset-4 group-hover:underline">{tool.title}</span>
                    <span className="block text-sm text-muted">{tool.about}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

const FROM_PAPERS = [
  {
    command: "/exam", icon: ChartNoAxesColumn, title: "Show what they ask", short: "What papers ask",
    about: "The topics, types of question and marks that keep coming back, lecturer by lecturer",
  },
  {
    command: "/predict", icon: Sparkles, title: "Predict the next questions", short: "Likely questions",
    about: "What is most likely to come up, with the evidence for each",
  },
];

/** What is known of the past papers, in a line, and the way to add to it. */
function PapersLine({
  shelf,
  past,
  onAddDocuments,
  onShelfChanged,
}: {
  shelf: ShelfInfo | null;
  past: PastPapers;
  onAddDocuments: () => void;
  onShelfChanged: () => void;
}) {
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  async function readThem() {
    setStarting(true);
    setError("");
    try {
      // Only an exam shelf has its papers read, and new ones as they arrive.
      if (shelf && shelf.preset !== "exam") {
        await shelvesApi.update(shelf.id ?? "default", { preset: "exam" });
        onShelfChanged();
      }
      await shelvesApi.readPapers(shelf?.id ?? "default");
      past.lookAgain();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start reading the papers.");
    } finally {
      setStarting(false);
    }
  }

  if (past.failed) {
    return (
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-body">
        The past papers of this shelf could not be loaded. You can still ask for an exam.
        <TextButton onClick={past.lookAgain}>Try again</TextButton>
      </p>
    );
  }
  if (!past.found) return <Skeleton className="h-5 w-3/5" />;

  const { papers, unread, reading } = past.found;
  const some = papers.length > 0;
  return (
    <div className="flex flex-col gap-2 text-sm text-body">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span>
          {some ? (
            <>A new paper follows <strong className="font-semibold text-strong">{describePapers(papers)}</strong>.</>
          ) : (
            "No past papers here yet, so a new paper follows your course documents. Add past papers and it follows your lecturer's style."
          )}
        </span>
        <TextButton onClick={onAddDocuments}>{some ? "Add more" : "Add past papers"}</TextButton>
      </p>
      {reading ? (
        <p role="status" className="flex items-center gap-2 text-muted">
          <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" aria-hidden />
          Reading your documents for past papers. This takes a minute or two.
        </p>
      ) : (
        unread > 0 && (
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-muted">
            {unread === 1 ? "1 document has" : `${unread} documents have`} not been checked for past papers.
            <TextButton onClick={() => void readThem()} disabled={starting}>
              {starting ? "Starting…" : unread === 1 ? "Check it" : "Check them"}
            </TextButton>
          </p>
        )
      )}
      {error && <Alert>{error}</Alert>}
    </div>
  );
}

function TextButton({ children, ...props }: { children: ReactNode; onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      className="font-medium text-strong underline decoration-line/30 underline-offset-[3px] transition-colors hover:decoration-star disabled:opacity-50"
      {...props}
    >
      {children}
    </button>
  );
}

// -- in a conversation ----------------------------------------------------------------

/** The same tools above the message box, once the chat has begun. */
export function ExamTools({
  shelf,
  busy,
  onSend,
}: {
  shelf: ShelfInfo | null;
  busy: boolean;
  onSend: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);

  function close() {
    setOpen(false);
    toggle.current?.focus();
  }

  return (
    <div className="relative mb-1.5">
      {open && <NewPaper shelf={shelf} busy={busy} onClose={close} onSend={(text) => { close(); onSend(text); }} />}
      {/* One line, which a narrow screen moves sideways. */}
      <div
        className="-m-1 flex gap-1 overflow-x-auto p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden [&>*]:shrink-0"
        role="group"
        aria-label="Exam tools"
      >
        <Button ref={toggle} size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <FilePlus2 className="h-3.5 w-3.5" />
          New exam paper
        </Button>
        {FROM_PAPERS.map((tool) => (
          <Button key={tool.command} size="sm" variant="ghost" disabled={busy} title={tool.about} onClick={() => onSend(tool.command)}>
            <tool.icon className="h-3.5 w-3.5" />
            {tool.short}
          </Button>
        ))}
      </div>
    </div>
  );
}

function NewPaper({
  shelf,
  busy,
  onClose,
  onSend,
}: {
  shelf: ShelfInfo | null;
  busy: boolean;
  onClose: () => void;
  onSend: (text: string) => void;
}) {
  const past = usePastPapers(shelf?.id ?? null, shelf?.files ?? 0);
  const panel = useRef<HTMLDivElement>(null);

  // A click anywhere else puts it away.
  useEffect(() => {
    const away = (e: PointerEvent) => {
      const at = e.target as Node;
      if (!panel.current?.parentElement?.contains(at)) onClose();
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [onClose]);

  return (
    <div
      ref={panel}
      role="dialog"
      aria-label="New exam paper"
      onKeyDown={(e) => e.key === "Escape" && onClose()}
      className="plate absolute inset-x-0 bottom-full z-20 mb-2 max-h-[min(40rem,70vh)] animate-develop overflow-y-auto p-4 shadow-lift sm:p-5"
    >
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold text-strong">New exam paper</h2>
        <Button size="sm" variant="ghost" aria-label="Close" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
      </div>
      <PaperFormFields past={past} busy={busy} onSend={onSend} autoFocus />
    </div>
  );
}
