import clsx from "clsx";
import { FolderOpen, PanelLeft } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import {
  ApiError,
  askLive,
  shelves as shelvesApi,
  threads as threadsApi,
  type LimitDetail,
  type ShelfInfo,
  type ThreadInfo,
  type TraceStep,
} from "../api";
import { DocumentsPanel } from "../components/DocumentsPanel";
import { ShelfPicker } from "../components/ShelfPicker";
import { Composer } from "../components/chat/Composer";
import { Message, type Turn } from "../components/chat/Message";
import { QuotaBanner } from "../components/chat/QuotaBanner";
import { RunStrip } from "../components/chat/RunStrip";
import { ThreadSidebar } from "../components/chat/ThreadSidebar";
import { Alert, Button } from "../components/ui";
import { useAuth } from "../lib/auth";
import { COMMANDS, parseCommand } from "../lib/commands";
import { pulse } from "../lib/nebula";

const MODEL_KEY = "graphrag_model";
const SHELF_KEY = "graphrag_shelf";

export default function Chat() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const { threadId } = useParams();

  const [threads, setThreads] = useState<ThreadInfo[]>([]);
  const [loadingThreads, setLoadingThreads] = useState(true);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [liveThread, setLiveThread] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [quota, setQuota] = useState<LimitDetail | null>(null);
  const [showDocs, setShowDocs] = useState(false);
  const [showThreads, setShowThreads] = useState(false);
  const [shelves, setShelves] = useState<ShelfInfo[]>([]);
  const [maxShelves, setMaxShelves] = useState(0);
  const [shelfId, setShelfId] = useState<string | null>(
    () => localStorage.getItem(SHELF_KEY) || null,
  );
  // The job preset. Seeded from the active shelf's default, then whatever the
  // user last chose — a shelf's preset is a starting point, not a lock.
  const [preset, setPreset] = useState("general");
  const [model, setModel] = useState(
    () => localStorage.getItem(MODEL_KEY) ?? me?.default_model ?? "",
  );

  const presets = me?.presets ?? [];
  const activeShelf =
    shelves.find((s) => (s.id ?? null) === shelfId) ?? shelves[0] ?? null;
  const shelfName = activeShelf?.name ?? "your documents";

  const scrollRef = useRef<HTMLDivElement>(null);
  // Follow the stream only while the reader is at the bottom. Someone who
  // scrolled up to re-read must not be dragged back down by every token.
  const pinned = useRef(true);
  const abortRef = useRef<AbortController | null>(null);
  // send() creates a thread inline and navigates to it, which fires the
  // transcript-load effect for a thread whose first message isn't saved yet.
  // This holds the id being streamed into, so that effect leaves the live
  // turns alone instead of replacing them with an empty transcript.
  const streamingRef = useRef<string | null>(null);

  useEffect(() => localStorage.setItem(MODEL_KEY, model), [model]);
  useEffect(() => localStorage.setItem(SHELF_KEY, shelfId ?? ""), [shelfId]);

  const loadThreads = useCallback(async () => {
    try {
      setThreads((await threadsApi.list()).threads);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load conversations.");
    } finally {
      setLoadingThreads(false);
    }
  }, []);

  const loadShelves = useCallback(async () => {
    try {
      const data = await shelvesApi.list();
      setShelves(data.shelves);
      setMaxShelves(data.max_shelves);
      // A remembered shelf that no longer exists must not leave the picker
      // pointing at nothing — and must not be sent to the server.
      setShelfId((current) =>
        data.shelves.some((s) => (s.id ?? null) === current)
          ? current
          : (data.shelves[0]?.id ?? null),
      );
    } catch {
      // Shelves need a database. Without one the server answers from the
      // default shelf anyway, so the chat stays usable without a picker.
    }
  }, []);

  useEffect(() => {
    void loadThreads();
    void loadShelves();
  }, [loadThreads, loadShelves]);

  // The active shelf seeds the mode: opening the maths shelf selects Study
  // without the user re-picking it every session.
  useEffect(() => {
    if (activeShelf) setPreset(activeShelf.preset);
  }, [activeShelf?.id, activeShelf?.preset]);

  // Load a conversation's transcript when the route changes.
  useEffect(() => {
    setShowThreads(false);
    // Leaving a thread that is still answering: stop it, so its remaining
    // events don't land in whatever thread we're about to show.
    if (streamingRef.current && streamingRef.current !== threadId) {
      abortRef.current?.abort();
      abortRef.current = null;
      streamingRef.current = null;
      setLiveThread(null);
      setBusy(false);
    }

    if (!threadId) {
      setTurns([]);
      return;
    }
    if (streamingRef.current === threadId) return;
    let cancelled = false;
    (async () => {
      try {
        const data = await threadsApi.messages(threadId);
        if (cancelled) return;
        pinned.current = true;
        setTurns(
          data.messages.map((m) => ({
            role: m.role,
            content: m.content,
            sources: m.sources?.length ? m.sources : undefined,
          })),
        );
        // Follow the conversation to its shelf: the server answers from the
        // thread's shelf regardless, so the picker must agree with it.
        setShelfId(data.thread.shelf_id ?? null);
      } catch {
        if (!cancelled) navigate("/chat", { replace: true });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [threadId, navigate]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [turns]);

  function createThread() {
    if (threadId) navigate("/chat");
    else setTurns([]);
    setShowThreads(false);
  }

  async function createShelf(name: string, newPreset: string) {
    const shelf = await shelvesApi.create(name, newPreset);
    await loadShelves();
    // Switch to it, and leave any open conversation: the new shelf has no
    // documents yet and the current thread belongs to a different one.
    setShelfId(shelf.id);
    if (threadId) navigate("/chat");
    setShowDocs(true);
  }

  async function removeShelf(id: string) {
    try {
      await shelvesApi.remove(id);
      await Promise.all([loadShelves(), loadThreads()]);
      if (shelfId === id) setShelfId(null);
      if (threadId) navigate("/chat");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the shelf.");
    }
  }

  function selectShelf(id: string | null) {
    setShelfId(id);
    // A conversation belongs to one shelf, so switching shelves leaves it.
    if (threadId) navigate("/chat");
  }

  async function removeThread(id: string) {
    await threadsApi.remove(id);
    setThreads((prev) => prev.filter((t) => t.id !== id));
    if (id === threadId) navigate("/chat", { replace: true });
  }

  function stop() {
    abortRef.current?.abort();
    abortRef.current = null;
    streamingRef.current = null;
    setLiveThread(null);
    setBusy(false);
    setTurns((prev) => {
      const last = prev[prev.length - 1];
      if (!last?.live) return prev;
      return [
        ...prev.slice(0, -1),
        {
          ...last,
          live: false,
          // A stopped draft never reached the guard, so it is not shown as an
          // answer — only the run that was cut short.
          content: "",
          error: "Stopped. Nothing from this run was saved.",
        },
      ];
    });
  }

  /** A reply the page writes itself, for a "/" command that runs here. */
  function say(text: string) {
    setTurns((prev) => [...prev, { role: "assistant", content: text, local: true }]);
  }

  /** The "/" commands that run in the page: nothing reaches the model. */
  async function runAction(name: string, rest: string) {
    const arg = rest.trim();
    switch (name) {
      case "new":
        createThread();
        return;
      case "docs":
        setShowDocs(true);
        return;
      case "shelf": {
        if (!arg) {
          say("Your shelves: " + shelves.map((s) => s.name).join(", ") + ". Type /shelf and a name.");
          return;
        }
        const wanted = arg.toLowerCase();
        const found =
          shelves.find((s) => s.name.toLowerCase() === wanted) ??
          shelves.find((s) => s.name.toLowerCase().startsWith(wanted)) ??
          shelves.find((s) => s.name.toLowerCase().includes(wanted));
        if (found) selectShelf(found.id);
        else say(`No shelf called "${arg}". Your shelves: ${shelves.map((s) => s.name).join(", ")}.`);
        return;
      }
      case "mode": {
        const wanted = arg.toLowerCase();
        const found = presets.find(
          (p) => p.id === wanted || p.label.toLowerCase() === wanted || p.label.toLowerCase().startsWith(wanted),
        );
        if (!arg || !found) {
          say(
            (arg ? `No mode called "${arg}". ` : "") +
              "Modes: " + presets.map((p) => `${p.label} (/mode ${p.id})`).join(", ") + ".",
          );
          return;
        }
        setPreset(found.id);
        say(`Answers now use ${found.label} mode.`);
        return;
      }
      case "web": {
        const on = /^(on|yes|enable)$/i.test(arg) ? true : /^(off|no|disable)$/i.test(arg) ? false : null;
        if (on === null) {
          const now = activeShelf?.external_tools !== false;
          say(`Web search is ${now ? "on" : "off"} for ${shelfName}. Type /web on or /web off.`);
          return;
        }
        try {
          await shelvesApi.update(activeShelf?.id ?? "default", { external_tools: on });
          await loadShelves();
          say(
            on
              ? `Web search is on for ${shelfName}: answers may search the web when your documents fall short.`
              : `Web search is off for ${shelfName}: answers use your documents only.`,
          );
        } catch (err) {
          setError(err instanceof Error ? err.message : "Could not change web search.");
        }
        return;
      }
      case "help":
      default:
        say(
          "**Commands**\n\n" +
            COMMANDS.map((c) => `- \`/${c.name}${c.hint ? " " + c.hint : ""}\`: ${c.about}`).join("\n") +
            "\n\nStudy commands write from your documents. On an exam shelf, /exam, /predict and /mock read the past papers.",
        );
    }
  }

  async function send(text?: string) {
    const question = (text ?? input).trim();
    if (!question || busy) return;
    const parsed = parseCommand(question);
    if (parsed?.command.kind === "action") {
      setInput("");
      setError("");
      await runAction(parsed.command.name, parsed.rest);
      return;
    }
    const command = parsed?.command.kind === "study" ? parsed.command.name : undefined;

    setError("");
    setQuota(null);
    setInput("");
    setBusy(true);

    // A conversation is created on the first message rather than up front, so
    // opening the app doesn't litter the list with empty threads.
    let id = threadId;
    if (!id) {
      try {
        const thread = await threadsApi.create("New chat", shelfId);
        setThreads((prev) => [thread, ...prev]);
        id = thread.id;
        // Mark before navigating so the load effect skips this thread.
        streamingRef.current = id;
        navigate(`/chat/${thread.id}`, { replace: true });
      } catch (err) {
        setBusy(false);
        if (err instanceof ApiError && err.limit) setQuota(err.limit);
        else setError(err instanceof Error ? err.message : "Could not start a conversation.");
        return;
      }
    }

    streamingRef.current = id;
    setLiveThread(id);
    pinned.current = true;
    setTurns((prev) => [
      ...prev,
      { role: "user", content: question },
      { role: "assistant", content: "", live: true, steps: [] },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    // Every updater guards an empty list and a turn that is no longer live:
    // resets can race the stream, and a late event must never write into a
    // finished answer or an undefined one.
    const patchLive = (change: (t: Turn) => Partial<Turn>) =>
      setTurns((prev) => {
        const last = prev[prev.length - 1];
        if (!last || last.role !== "assistant" || !last.live) return prev;
        return [...prev.slice(0, -1), { ...last, ...change(last) }];
      });

    // Tokens arrive far faster than the screen redraws; parsing markdown for
    // each one is what makes a stream stutter. Gather them and paint once a
    // frame.
    let draft = "";
    let frame = 0;
    const paint = () => {
      frame = 0;
      const text = draft;
      patchLive(() => ({ content: text }));
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(paint);
    };

    try {
      await askLive(
        { question, preset, thread_id: id, model: model || undefined, shelf_id: shelfId, command },
        {
          onStep: (step: TraceStep) =>
            patchLive((t) => {
              const steps = t.steps ?? [];
              const i = steps.findIndex((s) => s.id === step.id);
              return { steps: i < 0 ? [...steps, step] : steps.map((s, k) => (k === i ? step : s)) };
            }),
          onTool: (tool) => patchLive(() => ({ tool })),
          onDraft: (kind) => {
            draft = "";
            cancelAnimationFrame(frame);
            frame = 0;
            patchLive(() => ({ content: "", draftKind: kind }));
          },
          onToken: (text) => {
            draft += text;
            schedule();
          },
          onReplace: (text) => {
            draft = text;
            schedule();
          },
          onFinal: (final) => {
            cancelAnimationFrame(frame);
            frame = 0;
            const shown = draft;
            pulse(final.outcome === "blocked" ? "sii" : "star", 0.7);
            patchLive(() => ({
              live: false,
              content: final.answer,
              sources: final.sources?.length ? final.sources : undefined,
              safety: final.safety ?? undefined,
              outcome: final.outcome,
              traceId: final.trace_id,
              // A block withdraws what was on screen: keep it just long enough
              // to leave visibly instead of vanishing.
              withdrawn: final.outcome === "blocked" && shown.trim() ? shown : undefined,
            }));
          },
        },
        controller.signal,
      );
      // The title is set server-side from the first question; reflect it.
      void loadThreads();
    } catch (err) {
      cancelAnimationFrame(frame);
      if (controller.signal.aborted) {
        // stop() or a thread switch already settled the turn.
      } else if (err instanceof ApiError && err.limit) {
        setQuota(err.limit);
        setTurns((prev) => prev.slice(0, -2)); // the question was never asked
        setInput(question);
      } else {
        patchLive(() => ({
          live: false,
          content: "",
          error: err instanceof Error ? err.message : "Something went wrong.",
        }));
      }
    } finally {
      // A stream that ended without `final` (dropped connection) must not
      // leave a draft looking like an answer.
      patchLive(() => ({
        live: false,
        content: "",
        error: "The connection closed before the answer was confirmed. Nothing was saved.",
      }));
      // Only tear down if this stream still owns the refs: a thread switch or
      // the stop button may already have started something newer.
      if (abortRef.current === controller) {
        abortRef.current = null;
        streamingRef.current = null;
        setLiveThread(null);
        setBusy(false);
      }
    }
  }

  const shelfPicker =
    shelves.length > 0 ? (
      <ShelfPicker
        shelves={shelves}
        activeId={activeShelf?.id ?? null}
        presets={presets}
        maxShelves={maxShelves}
        disabled={busy}
        onSelect={selectShelf}
        onCreate={createShelf}
        onDelete={removeShelf}
      />
    ) : undefined;

  return (
    <div className="relative flex h-full gap-3">
      {/* On narrow screens the list becomes a sheet over the conversation. */}
      {showThreads && (
        <div
          className="fixed inset-0 z-30 bg-void/60 md:hidden"
          onClick={() => setShowThreads(false)}
          aria-hidden
        />
      )}
      <ThreadSidebar
        threads={threads}
        activeId={threadId ?? null}
        liveId={liveThread}
        loading={loadingThreads}
        header={shelfPicker}
        onSelect={(tid) => navigate(`/chat/${tid}`)}
        onCreate={createThread}
        onDelete={removeThread}
        className={clsx(
          "max-md:fixed max-md:inset-y-3 max-md:left-3 max-md:z-40 max-md:shadow-lift",
          showThreads ? "max-md:flex max-md:animate-slide-in-up" : "max-md:hidden",
        )}
      />

      <section className="flex min-w-0 flex-1 flex-col" aria-label="Conversation">
        <div className="flex h-10 shrink-0 items-center gap-2 px-1">
          <Button
            size="sm"
            variant="ghost"
            className="md:hidden"
            onClick={() => setShowThreads(true)}
            aria-label="Conversations"
          >
            <PanelLeft className="h-4 w-4" />
          </Button>
          <p className="min-w-0 truncate text-sm text-muted md:hidden">{shelfName}</p>
          {!showDocs && (
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setShowDocs(true)}>
              <FolderOpen className="h-4 w-4" />
              Documents
            </Button>
          )}
        </div>

        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto px-2 sm:px-6"
          onScroll={(e) => {
            const el = e.currentTarget;
            pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
          }}
        >
          <div className="mx-auto flex max-w-[46rem] flex-col gap-10 py-6">
            {quota && <QuotaBanner detail={quota} />}
            {error && <Alert>{error}</Alert>}

            {turns.length === 0 && !quota && (
              <Intro shelfName={activeShelf?.name ?? null} onAddDocuments={() => setShowDocs(true)} />
            )}

            {turns.map((turn, i) => (
              <Message key={i} turn={turn} />
            ))}
          </div>
        </div>

        <div className="mx-auto w-full max-w-[46rem] px-2 pb-1 pt-2 sm:px-6">
          <Composer
            value={input}
            onChange={setInput}
            onSend={send}
            onStop={stop}
            busy={busy}
            preset={preset}
            onPresetChange={setPreset}
            presets={presets}
            model={model}
            onModelChange={setModel}
            models={me?.models ?? []}
            shelfName={activeShelf?.name ?? "your documents"}
          />
        </div>
      </section>

      {showDocs && (
        <DocumentsPanel
          onClose={() => setShowDocs(false)}
          shelfId={activeShelf?.id ?? null}
          shelfName={activeShelf?.name ?? "Documents"}
          onChanged={loadShelves}
          examMode={activeShelf?.preset === "exam"}
          className="max-lg:fixed max-lg:inset-y-3 max-lg:right-3 max-lg:z-40 max-lg:w-[min(22rem,calc(100vw-1.5rem))] max-lg:shadow-lift"
        />
      )}
    </div>
  );
}

/** The empty conversation. It shows the one thing that makes this assistant
 *  different before anything is asked: the path an answer will take. */
function Intro({
  shelfName,
  onAddDocuments,
}: {
  shelfName: string | null;
  onAddDocuments: () => void;
}) {
  return (
    <div className="pt-[8vh] animate-develop">
      <h1 className="display text-3xl">
        {shelfName ? `Ask ${shelfName}` : "Ask your documents"}
      </h1>
      <p className="mt-3 max-w-[54ch] text-body">
        Every answer is built in the open. The stages below light up as they run: the
        question is screened, three searches go looking, and the answer is checked
        before it is kept.
      </p>
      <div className="mt-8 max-w-[40rem] opacity-80">
        <RunStrip steps={[]} finished={false} preview />
      </div>
      <div className="mt-8">
        <Button variant="secondary" onClick={onAddDocuments}>
          <FolderOpen className="h-4 w-4" />
          Add documents
        </Button>
      </div>
    </div>
  );
}
