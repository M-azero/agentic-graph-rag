// What every conversation holds and is doing, kept outside the page that shows
// it.
//
// The chat page used to own the one answer being written, so opening another
// chat threw it away. An answer belongs to its conversation: it goes on here
// while other chats are open, several can be written at once, and each is
// there on the way back, finished or still going.
//
// The server keeps writing whoever is watching
// (src/graphrag/api/live_answers.py). So a page that lost its connection, or
// was reloaded, picks the same answer up again from its first word.

import { useSyncExternalStore } from "react";

import {
  ApiError,
  askLive,
  followLive,
  threads as threadsApi,
  type LiveHandlers,
  type LiveQuestion,
  type MessageInfo,
  type SafetyInfo,
  type Source,
  type ThreadInfo,
  type TraceStep,
} from "../api";
import { parseCommand } from "./commands";
import { pulse } from "./nebula";

export interface Turn {
  role: "user" | "assistant";
  /** What is on screen: the current draft while live, the final answer after. */
  content: string;
  sources?: Source[];
  error?: string;
  /** What the server said went wrong, under `error`. */
  errorDetail?: string;
  safety?: SafetyInfo;
  // -- the live run ----------------------------------------------------------
  live?: boolean;
  steps?: TraceStep[];
  tool?: string;
  /** The "/" command it answers, which decides the path of its run. */
  command?: string;
  /** "answer" while the agent writes, "revision" when the reviewer rewrites. */
  draftKind?: string;
  /** From `final`: ok | flagged | refused | off_topic | blocked | redacted
   *  | repaired | chat | declined. */
  outcome?: string;
  traceId?: string | null;
  /** The draft the guard withdrew, kept just long enough to leave visibly. */
  withdrawn?: string;
  /** The connection dropped; the answer is being picked up again. */
  reconnecting?: boolean;
  /** Its question has no answer, and can be asked again. */
  unanswered?: boolean;
  /** Written by the page itself (a "/" command's reply), never by the model
   *  and never saved. */
  local?: boolean;
}

export interface Conversation {
  turns: Turn[];
  /** An answer is being written in it. */
  live: boolean;
  /** Its transcript is here. Until then there is nothing to add a question to. */
  loaded: boolean;
  /** The shelf it is pinned to, once known. */
  shelfId?: string | null;
}

/** What the conversation list marks. A new object whenever one of them moves. */
export interface Activity {
  live: ReadonlySet<string>;
  /** Answered while the person was somewhere else, and not opened since. */
  unseen: ReadonlySet<string>;
  /** How many answers have ended: a change means the list is out of date. */
  ended: number;
}

/** The chat that has no conversation yet: only the page's own notes. */
export const NEW_CHAT = "new";

const NOTHING: Conversation = { turns: [], live: false, loaded: false };
const STOPPED = "Stopped. No answer was saved.";
const FAILED = "Something went wrong, so this question has no answer.";
const CUT_OFF = "This question has no answer. It was stopped, or the server restarted.";
const NOT_SENT = "The server could not be reached, so your question was not sent.";
const LOST =
  "The connection was lost. Your answer may still be on its way: open this chat again in a moment.";

// How long to wait before each try at picking an answer up again. A restart of
// the server takes well under the minute they add up to.
const TRY_AGAIN_MS = [400, 1000, 2000, 4000, 8000, 15000, 30000];

// Each answer being read holds a connection, and over plain HTTP a browser has
// six for the whole site: six answers at once, and nothing else would load. So
// no more than this many are read, and the others wait their turn. The server
// writes them all the same.
const MOST_READ = 4;

const held = new Map<string, Conversation>([[NEW_CHAT, { ...NOTHING, loaded: true }]]);
const readers = new Map<string, AbortController>();
const loading = new Map<string, Promise<void>>();
const unseen = new Set<string>();
const listeners = new Set<() => void>();
let onScreen: string | null = null;
let activity: Activity = { live: new Set(), unseen: new Set(), ended: 0 };
// Moves on when everything is forgotten, so an answer to a request made for
// the last account is not kept for the next one.
let era = 0;

// -- reading the store ------------------------------------------------------------

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** A conversation, as it changes. Another chat's words do not re-render it. */
export function useConversation(id: string): Conversation {
  return useSyncExternalStore(subscribe, () => held.get(id) ?? NOTHING);
}

export function useActivity(): Activity {
  return useSyncExternalStore(subscribe, () => activity);
}

// -- writing it -------------------------------------------------------------------

function write(id: string, change: (c: Conversation) => Partial<Conversation>): void {
  const before = held.get(id) ?? NOTHING;
  const after = { ...before, ...change(before) };
  held.set(id, after);
  if (before.live !== after.live) mark(before.live ? 1 : 0);
  listeners.forEach((l) => l());
}

function mark(ended = 0): void {
  activity = {
    live: new Set([...held].filter(([, c]) => c.live).map(([id]) => id)),
    unseen: new Set(unseen),
    ended: activity.ended + ended,
  };
}

/** Change the turn being written. A late event must never write into a
 *  finished answer, so a turn that is no longer live is left alone. */
function patchLive(id: string, change: (t: Turn) => Partial<Turn>): void {
  const now = held.get(id);
  const last = now?.turns[now.turns.length - 1];
  if (!now || !last?.live) return;
  write(id, () => ({ turns: [...now.turns.slice(0, -1), { ...last, ...change(last) }] }));
}

/** The answer has ended, one way or another. */
function settle(id: string, change: Partial<Turn>): void {
  const now = held.get(id);
  const last = now?.turns[now.turns.length - 1];
  if (!now || !last?.live) return;
  // Stopping is the person's own doing, and no news to them.
  if (id !== onScreen && change.error !== STOPPED) unseen.add(id);
  write(id, () => ({
    live: false,
    turns: [
      ...now.turns.slice(0, -1),
      { ...last, live: false, reconnecting: false, ...change },
    ],
  }));
}

// -- what the page does with it -----------------------------------------------------

/** Show a conversation: what is here already, at once, then what was saved.
 *  Rejects when there is no such conversation. */
export function openChat(id: string): Promise<void> {
  onScreen = id;
  if (unseen.delete(id)) {
    mark();
    listeners.forEach((l) => l());
  }
  return load(id);
}

/** The page shows something else, or is gone. */
export function leaveChat(id: string): void {
  if (onScreen === id) onScreen = null;
}

/** Start the new-chat page afresh. */
export function clearNewChat(): void {
  onScreen = null;
  write(NEW_CHAT, () => ({ turns: [] }));
}

/** A conversation that was just created, with the notes the new-chat page had
 *  already shown above the first question. */
export function adoptNewChat(thread: ThreadInfo): void {
  const notes = held.get(NEW_CHAT)?.turns ?? [];
  write(thread.id, () => ({ turns: notes, loaded: true, shelfId: thread.shelf_id }));
  write(NEW_CHAT, () => ({ turns: [] }));
}

/** A reply the page writes itself, for a "/" command that runs here. */
export function say(id: string, text: string): void {
  write(id, (c) => ({ turns: [...c.turns, { role: "assistant", content: text, local: true }] }));
}

/** Forget a deleted conversation, and stop listening to it. */
export function forgetChat(id: string): void {
  held.delete(id);
  readers.get(id)?.abort();
  unseen.delete(id);
  mark();
  listeners.forEach((l) => l());
}

/** Forget everything: another account may sign in on this page. */
export function forgetAll(): void {
  const open = [...readers.values()];
  era++;
  loading.clear();
  held.clear();
  held.set(NEW_CHAT, { ...NOTHING, loaded: true });
  unseen.clear();
  onScreen = null;
  open.forEach((reader) => reader.abort());
  mark();
  listeners.forEach((l) => l());
}

/** Follow the answers the server says are being written but this page is not
 *  reading: after a reload, or asked from another device. */
export function followAll(threads: ThreadInfo[]): void {
  for (const t of threads) {
    // One that fails now is picked up when its chat is opened.
    if (t.answering) load(t.id).catch(() => undefined);
  }
}

/** Ask a question in a conversation. Resolves once the answer has ended;
 *  with the refusal when the question was never asked (a limit, or a chat
 *  that is still busy). */
export async function ask(id: string, body: LiveQuestion): Promise<ApiError | null> {
  write(id, (c) => ({
    live: true,
    turns: [...withoutUnanswered(c.turns, body.question),
      { role: "user", content: body.question },
      { role: "assistant", content: "", live: true, steps: [], command: body.command }],
  }));
  try {
    if (await read(id, (h, signal) => askLive({ ...body, thread_id: id }, h, signal))) return null;
  } catch (err) {
    if (!held.has(id)) return null; // deleted, or signed out
    if (err instanceof ApiError) {
      if (err.status !== 429 && err.status !== 409) {
        settle(id, { content: "", error: err.message, unanswered: true });
        return null;
      }
      write(id, (c) => ({ live: false, turns: c.turns.slice(0, -2) }));
      // Busy with a question from another tab or device: show that one.
      if (err.status === 409) load(id).catch(() => undefined);
      return err;
    }
  }
  await recover(id);
  return null;
}

/** Stop the answer being written. The stream itself says when it has: until
 *  then it may still finish. */
export async function stopAnswer(id: string): Promise<void> {
  await threadsApi.stop(id);
}

// -- following a run ----------------------------------------------------------------

/** Wait until one more answer can be read. The one on screen does not wait. */
async function room(id: string): Promise<void> {
  while (readers.size >= MOST_READ && id !== onScreen && held.get(id)?.live) await pause(1000);
}

/** Let go of an answer nobody is looking at, for one that cannot wait. It is
 *  picked up again when there is room (`recover`). */
function makeRoom(id: string): void {
  if (readers.size < MOST_READ) return;
  const other = [...readers.keys()].find((r) => r !== id && r !== onScreen);
  if (other) readers.get(other)?.abort();
}

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Read one stream into the conversation's live turn. True when the run was
 *  heard to its end, false when the stream was cut before it. */
async function read(
  id: string,
  connect: (handlers: LiveHandlers, signal: AbortSignal) => Promise<void>,
): Promise<boolean> {
  makeRoom(id);
  const reader = new AbortController();
  readers.set(id, reader);

  // Tokens arrive far faster than the screen redraws; parsing markdown for
  // each one is what makes a stream stutter. Gather them and paint once a
  // frame.
  let draft = "";
  let frame = 0;
  let heard = false;
  const unpaint = () => {
    cancelAnimationFrame(frame);
    frame = 0;
  };
  const schedule = () => {
    if (!frame) {
      frame = requestAnimationFrame(() => {
        frame = 0;
        patchLive(id, () => ({ content: draft }));
      });
    }
  };
  const end = (change: Partial<Turn>) => {
    heard = true;
    unpaint();
    settle(id, change);
  };

  try {
    await connect(
      {
        onStep: (step) =>
          patchLive(id, (t) => {
            const steps = t.steps ?? [];
            const i = steps.findIndex((s) => s.id === step.id);
            return { steps: i < 0 ? [...steps, step] : steps.map((s, k) => (k === i ? step : s)) };
          }),
        onTool: (tool) => patchLive(id, () => ({ tool })),
        onDraft: (kind) => {
          draft = "";
          unpaint();
          patchLive(id, () => ({ content: "", draftKind: kind }));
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
          if (id === onScreen) pulse(final.outcome === "blocked" ? "sii" : "star", 0.7);
          end({
            content: final.answer,
            sources: final.sources?.length ? final.sources : undefined,
            safety: final.safety ?? undefined,
            outcome: final.outcome,
            traceId: final.trace_id,
            // A block withdraws what was on screen: keep it just long enough
            // to leave visibly instead of vanishing.
            withdrawn: final.outcome === "blocked" && draft.trim() ? draft : undefined,
          });
        },
        // A draft that never reached the guard is not shown as an answer.
        onError: (message) =>
          end({ content: "", error: FAILED, errorDetail: message, unanswered: true }),
        onStopped: () => end({ content: "", error: STOPPED, unanswered: true }),
      },
      reader.signal,
    );
  } finally {
    unpaint();
    if (readers.get(id) === reader) readers.delete(id);
  }
  return heard;
}

/** Bring a conversation in from the server, and follow its answer when one is
 *  being written. Asking twice at once asks once. */
function load(id: string): Promise<void> {
  if (held.get(id)?.live) return Promise.resolve();
  const already = loading.get(id);
  if (already) return already;
  const now = era;
  const going = threadsApi
    .messages(id)
    .then((saved) => {
      // Signed out, or asked something, while this was on its way.
      if (era !== now || held.get(id)?.live) return;
      if (!saved.thread.answering) return keep(id, saved);
      void follow(id, saved).then((heard) => (heard ? undefined : recover(id)));
    })
    .finally(() => {
      if (loading.get(id) === going) loading.delete(id);
    });
  loading.set(id, going);
  return going;
}

interface Saved {
  thread: ThreadInfo;
  messages: MessageInfo[];
}

/** Follow an answer from its first word, under the transcript so far. False
 *  when it was not heard to its end. */
async function follow(id: string, saved: Saved): Promise<boolean> {
  const turns = fromSaved(saved.messages);
  if (turns[turns.length - 1]?.unanswered) turns.pop();
  const command = parseCommand(turns[turns.length - 1]?.content ?? "")?.command.name;
  write(id, () => ({
    live: true,
    loaded: true,
    shelfId: saved.thread.shelf_id,
    turns: [...turns, { role: "assistant", content: "", live: true, steps: [], command }],
  }));
  await room(id);
  if (!held.get(id)?.live) return true; // deleted or signed out meanwhile
  try {
    return await read(id, (h, signal) => followLive(id, h, signal));
  } catch {
    return !held.has(id); // deleted or signed out: nothing left to hear
  }
}

/** The connection went, the answer most likely did not. Find out, and pick it
 *  up again or show what was saved of it. */
async function recover(id: string): Promise<void> {
  await room(id);
  patchLive(id, () => ({ reconnecting: true }));
  for (const wait of TRY_AGAIN_MS) {
    await pause(wait);
    if (!held.get(id)?.live) return;
    try {
      const saved = await threadsApi.messages(id);
      const now = held.get(id);
      if (!now?.live) return;
      const asked = (list: { role: string }[]) => list.filter((m) => m.role === "user").length;
      if (asked(saved.messages) < asked(now.turns)) {
        settle(id, { content: "", error: NOT_SENT, unanswered: true });
        return;
      }
      if (!saved.thread.answering) return keep(id, saved, true);
      if (await follow(id, saved)) return;
      patchLive(id, () => ({ reconnecting: true }));
    } catch (err) {
      // Signed out, or the chat is gone: waiting will not bring it back.
      if (err instanceof ApiError && err.status < 500) break;
    }
  }
  settle(id, { content: "", error: LOST });
}

/** Settle on the saved transcript. What is here already is kept when it says
 *  the same: it also has each answer's run and the page's own notes. */
function keep(id: string, saved: Saved, ended = false): void {
  const turns = fromSaved(saved.messages);
  const now = held.get(id);
  const answers = (list: Turn[]) =>
    list.filter((t) => t.role === "assistant" && !t.local).map((t) => t.content);
  const same =
    !!now?.loaded && !now.live && answers(now.turns).join("\u0000") === answers(turns).join("\u0000");
  if (ended && id !== onScreen) unseen.add(id);
  write(id, () => ({
    live: false,
    loaded: true,
    shelfId: saved.thread.shelf_id,
    turns: same ? now.turns : turns,
  }));
}

function fromSaved(messages: MessageInfo[]): Turn[] {
  const turns: Turn[] = [];
  messages.forEach((m, i) => {
    turns.push({
      role: m.role,
      content: m.content,
      sources: m.sources?.length ? m.sources : undefined,
    });
    // A question is saved when it is asked, its answer when there is one.
    if (m.role === "user" && messages[i + 1]?.role !== "assistant") {
      turns.push({ role: "assistant", content: "", error: CUT_OFF, unanswered: true });
    }
  });
  return turns;
}

/** Asking the same question again takes the place of the try that failed, as
 *  it does in the saved transcript. */
function withoutUnanswered(turns: Turn[], question: string): Turn[] {
  const last = turns[turns.length - 1];
  const asked = turns[turns.length - 2];
  const again = last?.role === "assistant" && !last.local && !last.content
    && asked?.role === "user" && asked.content === question;
  return again ? turns.slice(0, -2) : turns;
}
