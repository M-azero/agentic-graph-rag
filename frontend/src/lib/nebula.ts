// The gas reacts to the work. When a stage ignites, the nebula behind the
// page brightens briefly in that stage's emission colour — young stars light
// the gas around them, which is the whole visual idea of this app.
//
// A tiny pub/sub rather than context: the field is one canvas behind
// everything, the stages that pulse it are scattered through the tree, and a
// pulse is fire-and-forget — nothing re-renders because of one.

export type Channel = "oiii" | "halpha" | "sii" | "star";

type Listener = (channel: Channel, amount: number) => void;

const listeners = new Set<Listener>();

export function pulse(channel: Channel, amount = 1): void {
  listeners.forEach((l) => l(channel, amount));
}

export function onPulse(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Which emission line a retrieval leg (or retriever name) shines in. */
export function channelOf(name: string | undefined | null): Channel {
  const n = (name ?? "").toLowerCase();
  if (n.includes("vector") || n.includes("dense") || n.includes("semantic")) return "oiii";
  if (n.includes("graph") || n.includes("entity") || n.includes("communit")) return "halpha";
  if (n.includes("keyword") || n.includes("fulltext") || n.includes("bm25")) return "sii";
  return "star";
}

export const CHANNEL_LABEL: Record<Channel, string> = {
  oiii: "Meaning",
  halpha: "Connections",
  sii: "Exact terms",
  star: "Fused",
};
