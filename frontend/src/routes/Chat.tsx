import clsx from "clsx";
import { FolderOpen, PanelLeft } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import {
  ApiError,
  shelves as shelvesApi,
  threads as threadsApi,
  type LimitDetail,
  type ShelfInfo,
  type ThreadInfo,
} from "../api";
import { DocumentsPanel } from "../components/DocumentsPanel";
import { ShelfPicker } from "../components/ShelfPicker";
import { Composer } from "../components/chat/Composer";
import { ExamStart, ExamTools } from "../components/chat/Exam";
import { Message } from "../components/chat/Message";
import { SheetChat } from "../components/chat/Practice";
import { QuotaBanner } from "../components/chat/QuotaBanner";
import { RunStrip } from "../components/chat/RunStrip";
import { ThreadSidebar } from "../components/chat/ThreadSidebar";
import { Alert, Button, Skeleton } from "../components/ui";
import { useAuth } from "../lib/auth";
import { COMMANDS, parseCommand } from "../lib/commands";
import {
  adoptNewChat,
  ask,
  clearNewChat,
  followAll,
  forgetChat,
  leaveChat,
  NEW_CHAT,
  openChat,
  say as sayIn,
  stopAnswer,
  useActivity,
  useConversation,
} from "../lib/conversations";
import { readFromTop } from "../lib/study";

const MODEL_KEY = "graphrag_model";
const SHELF_KEY = "graphrag_shelf";

export default function Chat() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const { threadId } = useParams();

  // The chat on screen, and what the others are doing. An answer belongs to
  // its conversation, not to this page: leaving one being written leaves it
  // going (lib/conversations.ts).
  const chatId = threadId ?? NEW_CHAT;
  const { turns, live: busy, loaded, shelfId: pinnedShelf } = useConversation(chatId);
  const activity = useActivity();

  const [threads, setThreads] = useState<ThreadInfo[]>([]);
  const [loadingThreads, setLoadingThreads] = useState(true);
  const [input, setInput] = useState("");
  // A first question is waiting for its conversation to be created.
  const [starting, setStarting] = useState(false);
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
  const examMode = preset === "exam";

  const scrollRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  // Follow the stream only while the reader is at the bottom. Someone who
  // scrolled up to re-read must not be dragged back down by every token.
  const pinned = useRef(true);
  // The answer that was shown from its top, and is not followed any more.
  const placed = useRef("");
  // The chat on screen, for work that finishes after the person moved on.
  const showing = useRef<string | null>(null);

  useEffect(() => localStorage.setItem(MODEL_KEY, model), [model]);
  useEffect(() => localStorage.setItem(SHELF_KEY, shelfId ?? ""), [shelfId]);

  const loadThreads = useCallback(async () => {
    try {
      const { threads: list } = await threadsApi.list();
      setThreads(list);
      followAll(list);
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

  // An answer that ends may have named its conversation, or moved it.
  useEffect(() => {
    if (activity.ended) void loadThreads();
  }, [activity.ended, loadThreads]);

  // Show the conversation the address names. The one being left goes on.
  useEffect(() => {
    showing.current = chatId;
    pinned.current = true;
    setShowThreads(false);
    setError("");
    setQuota(null);
    if (chatId === NEW_CHAT) clearNewChat();
    else {
      openChat(chatId).catch((err) => {
        if (showing.current !== chatId) return;
        if (err instanceof ApiError && err.status < 500) navigate("/chat", { replace: true });
        else setError("This conversation could not be loaded. Check your connection, then open it again.");
      });
    }
    return () => {
      showing.current = null;
      leaveChat(chatId);
    };
  }, [chatId, navigate]);

  // Follow the conversation to its shelf: the server answers from the
  // thread's shelf regardless, so the picker must agree with it.
  useEffect(() => {
    if (threadId && pinnedShelf !== undefined) setShelfId(pinnedShelf);
  }, [threadId, pinnedShelf]);

  // Follow an answer to its end while the reader is there. Questions to work on
  // are shown from the first one, once, and then left to grow below it.
  useEffect(() => {
    const el = scrollRef.current;
    const last = turns[turns.length - 1];
    if (!el || !last) return;
    if (last.role === "assistant" && readFromTop(last.content)) {
      const at = `${chatId}:${turns.length}`;
      const asked = listRef.current?.children[turns.length - 2];
      if (placed.current !== at && pinned.current) asked?.scrollIntoView({ block: "start" });
      placed.current = at;
    } else if (pinned.current) el.scrollTop = el.scrollHeight;
  }, [turns, chatId]);

  function createThread() {
    if (threadId) navigate("/chat");
    else clearNewChat();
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
    forgetChat(id);
    setThreads((prev) => prev.filter((t) => t.id !== id));
    if (id === threadId) navigate("/chat", { replace: true });
  }

  async function stop() {
    if (!threadId) return;
    try {
      await stopAnswer(threadId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not stop the answer.");
    }
  }

  /** A reply the page writes itself, for a "/" command that runs here. */
  const say = (text: string) => sayIn(chatId, text);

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
            "\n\nStudy commands write from your documents. On an exam shelf, `/exam`, `/predict` and `/mock` read the past papers. After `/mock`, `/test` and `/solve` you can add how many questions, `easy`, `medium` or `hard`, and `classical`, `like the past papers`, `mixed` or `multiple choice`.",
        );
    }
  }

  /** Ask what is in the box, or `text`. When it is refused, the question goes
   *  (back) into the box, unless it has a place of its own on the page. */
  async function send(text?: string, toBox = true) {
    const question = (text ?? input).trim();
    if (!question || busy || starting || !loaded) return;
    // Something else half typed in the box stays there.
    const emptyBox = () => {
      if (text === undefined || /^\/[a-z]*$/i.test(input)) setInput("");
    };
    const refill = () => {
      if (toBox) setInput((typed) => typed || question);
    };
    const parsed = parseCommand(question);
    if (parsed?.command.kind === "action") {
      emptyBox();
      setError("");
      await runAction(parsed.command.name, parsed.rest);
      return;
    }
    const command = parsed?.command.kind === "study" ? parsed.command.name : undefined;

    setError("");
    setQuota(null);
    emptyBox();

    // A conversation is created on the first message rather than up front, so
    // opening the app doesn't litter the list with empty threads.
    let thread = threads.find((t) => t.id === threadId);
    let id = threadId;
    if (!id) {
      setStarting(true);
      try {
        thread = await threadsApi.create("New chat", shelfId);
        adoptNewChat(thread);
        id = thread.id;
      } catch (err) {
        if (err instanceof ApiError && err.limit) setQuota(err.limit);
        else setError(err instanceof Error ? err.message : "Could not start a conversation.");
        refill();
        return;
      } finally {
        setStarting(false);
      }
    }

    // To the top of the list, under the name the server gives it too.
    const asked = thread && {
      ...thread,
      title: thread.title === "New chat" ? question.slice(0, 60) : thread.title,
      updated_at: new Date().toISOString(),
    };
    if (asked) setThreads((prev) => [asked, ...prev.filter((t) => t.id !== asked.id)]);

    pinned.current = true;
    const ended = ask(id, {
      question, preset, model: model || undefined, shelf_id: shelfId, command,
    });
    // Unless another chat was opened while this one was being created.
    if (!threadId && showing.current === NEW_CHAT) navigate(`/chat/${id}`, { replace: true });

    const refused = await ended;
    if (!refused) return;
    if (refused.limit) setQuota(refused.limit);
    else setError(refused.message);
    if (showing.current === id) refill();
  }

  // What the sheets of questions in the chat send: answers to mark, a hint.
  // The answers stay on the sheet, so they need no second place in the box.
  const sendNow = useRef(send);
  sendNow.current = send;
  const notNow = busy || starting || !loaded;
  const sheetChat = useMemo(
    () => ({ busy: notNow, send: (text: string) => void sendNow.current(text, false) }),
    [notNow],
  );

  /** The question above an answer that never came, asked once more. */
  const askAgain = () => void send(turns[turns.length - 2]?.content);

  const shelfPicker =
    shelves.length > 0 ? (
      <ShelfPicker
        shelves={shelves}
        activeId={activeShelf?.id ?? null}
        presets={presets}
        maxShelves={maxShelves}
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
        live={activity.live}
        unseen={activity.unseen}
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
          <div ref={listRef} className="mx-auto flex max-w-[46rem] flex-col gap-10 py-6">
            {!loaded && !error && (
              <div className="flex flex-col gap-6" aria-label="Loading the conversation">
                <Skeleton className="h-11 w-2/5 self-end" />
                <Skeleton className="h-28 w-full" />
              </div>
            )}
            {loaded && turns.length === 0 &&
              (examMode ? (
                <ExamStart
                  key={activeShelf?.id}
                  shelf={activeShelf}
                  busy={notNow}
                  onSend={send}
                  onAddDocuments={() => setShowDocs(true)}
                  onShelfChanged={loadShelves}
                />
              ) : (
                <Intro shelfName={activeShelf?.name ?? null} onAddDocuments={() => setShowDocs(true)} />
              ))}

            <SheetChat.Provider value={sheetChat}>
              {turns.map((turn, i) => (
                // The chat is in the key: a quiz half answered in one must not
                // lend its picks to the message in the same place in another.
                <Message
                  key={`${chatId}:${i}`}
                  turn={turn}
                  onAskAgain={turn.unanswered && i === turns.length - 1 ? askAgain : undefined}
                />
              ))}
            </SheetChat.Provider>
          </div>
        </div>

        <div className="mx-auto w-full max-w-[46rem] px-2 pb-1 pt-2 sm:px-6">
          {/* Next to the box, where whoever just asked is looking. */}
          {(quota || error) && (
            <div className="mb-2 flex flex-col gap-2">
              {quota && <QuotaBanner detail={quota} />}
              {error && <Alert>{error}</Alert>}
            </div>
          )}
          {examMode && turns.length > 0 && <ExamTools shelf={activeShelf} busy={notNow} onSend={send} />}
          <Composer
            value={input}
            onChange={setInput}
            onSend={send}
            onStop={stop}
            busy={busy}
            waiting={starting || !loaded}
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
