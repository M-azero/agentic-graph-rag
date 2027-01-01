// A run as a tree of stars, and where each star sits in the sky.
//
// The tree is real data and nothing else. Steps nest by `parent_id`, which the
// recorder sets from the step that was open when they started: the agent's
// tool calls sit under the agent, the three searches under the call that
// spawned them. The leaves are the passages a search actually returned
// (`output.top`). Before any run, the designed pipeline stands in, nested the
// way a run would nest it, so a first visit shows the whole shape.
//
// The layout is a radial tree: the question at the centre, one ring per level
// of depth, time running clockwise from the top. A node's sector of the circle
// is shared among its children by how much each holds, so the branch where the
// work went takes the room it needs.

import type { PipelineGraph, PipelineNode, TraceStep } from "../api";
import { fileName } from "./marks";
import { formatMs, headline, nodeChannel, type NodeState } from "./pipeline";

export type Channel = "oiii" | "halpha" | "sii" | "star";

export const ROOT = "root";

export interface Passage {
  chunkId: string;
  source: string;
  score: number | null;
  /** 1-based position in its search's results. */
  rank: number;
  /** 1-based position before reranking, when the reranker recorded it. */
  wasRank: number | null;
  snippet: string | null;
}

export interface SkyNode {
  /** A path of names from the root (`root/agent.run#0/tool.call#1`), so a
   *  node keeps its id while a live run streams in and a placeholder becomes
   *  the step that fills it. */
  id: string;
  kind: "root" | "step" | "stage" | "passage";
  name: string;
  label: string;
  depth: number;
  parent: string | null;
  children: string[];
  channel: Channel;
  step: TraceStep | null;
  spec: PipelineNode | null;
  passage: Passage | null;
}

export interface RunTree {
  nodes: Map<string, SkyNode>;
  /** Run length in ms: the latest moment any step reached. */
  duration: number;
  /** True while only the designed pipeline is shown. */
  template: boolean;
}

// What a run nests under what. Only for the waiting picture: a real run's
// nesting comes from its steps.
const NESTED: Record<string, string> = {
  "tool.call": "agent.run",
  "retrieval.vector": "tool.call",
  "retrieval.graph": "tool.call",
  "retrieval.keyword": "tool.call",
  "retrieval.fuse": "tool.call",
  "retrieval.rerank": "tool.call",
};

/** What a call asked for, in the reader's words. */
const TOOL_WORDS: Record<string, string> = {
  hybrid_search: "Search all three ways",
  vector_search: "Search by meaning",
  fulltext_search: "Search exact terms",
  graph_neighbors: "Follow connections",
  expand_subgraph: "Open the subgraph",
  get_entity: "Look up an entity",
  compare: "Compare",
  global_search: "Search the whole shelf",
  read_around: "Read around a passage",
};

export function toolWords(tool: string): string {
  return TOOL_WORDS[tool] ?? tool.replace(/_/g, " ");
}

// The ways exam work goes round the agent: a paper, marking, a hint. Only the
// one a run took is drawn, so an ordinary question keeps a ring that reads.
const EXAM_WAYS = [["paper.plan", "paper.write", "paper.check"], ["paper.mark"], ["paper.explain"]];

export function buildTree(
  graph: PipelineGraph | null,
  steps: TraceStep[],
  title: string,
  pipeline: string,
): RunTree {
  const nodes = new Map<string, SkyNode>();
  const taken = EXAM_WAYS.filter((way) => steps.some((s) => way.includes(s.name))).flat();
  const designed = (graph?.nodes ?? []).filter((n) => !n.name.startsWith("paper.") || taken.includes(n.name));
  const specOf = new Map(designed.map((n) => [n.name, n]));
  const orderOf = new Map(designed.map((n, i) => [n.name, i]));

  const root: SkyNode = {
    id: ROOT,
    kind: "root",
    name: ROOT,
    label: title || (pipeline === "ingest" ? "Your document" : "Your question"),
    depth: 0,
    parent: null,
    children: [],
    channel: "star",
    step: null,
    spec: null,
    passage: null,
  };
  nodes.set(ROOT, root);

  // Ids are paths, so siblings that share a name are told apart by count.
  const seen = new Map<string, number>();
  const childId = (parent: string, name: string) => {
    const key = `${parent}/${name}`;
    const n = seen.get(key) ?? 0;
    seen.set(key, n + 1);
    return `${key}#${n}`;
  };
  const attach = (node: SkyNode) => {
    nodes.set(node.id, node);
    nodes.get(node.parent!)!.children.push(node.id);
  };
  const stage = (name: string, parent: string): SkyNode => {
    const spec = specOf.get(name) ?? null;
    const node: SkyNode = {
      id: childId(parent, name),
      kind: "stage",
      name,
      label: spec?.label ?? name,
      depth: nodes.get(parent)!.depth + 1,
      parent,
      children: [],
      channel: nodeChannel(name),
      step: null,
      spec,
      passage: null,
    };
    attach(node);
    return node;
  };

  if (steps.length === 0) {
    const placed = new Map<string, string>();
    const place = (name: string): string => {
      const done = placed.get(name);
      if (done) return done;
      const above = NESTED[name];
      const parent = above && specOf.has(above) ? place(above) : ROOT;
      const id = stage(name, parent).id;
      placed.set(name, id);
      return id;
    };
    for (const n of designed) place(n.name);
    return { nodes, duration: 0, template: true };
  }

  const byId = new Map(steps.map((s) => [s.id, s]));
  const sorted = [...steps].sort(
    (a, b) => a.started_ms - b.started_ms || (orderOf.get(a.name) ?? 99) - (orderOf.get(b.name) ?? 99),
  );
  const kids = new Map<string | null, TraceStep[]>();
  for (const s of sorted) {
    const parent = s.parent_id && byId.has(s.parent_id) ? s.parent_id : null;
    const list = kids.get(parent) ?? [];
    list.push(s);
    kids.set(parent, list);
  }

  const addStep = (step: TraceStep, parent: string) => {
    const spec = specOf.get(step.name) ?? null;
    const tool = step.name === "tool.call" ? String(step.input?.tool ?? step.label ?? "") : "";
    const node: SkyNode = {
      id: childId(parent, step.name),
      kind: "step",
      name: step.name,
      label: tool ? toolWords(tool) : (spec?.label ?? step.label ?? step.name),
      depth: nodes.get(parent)!.depth + 1,
      parent,
      children: [],
      channel: nodeChannel(step.name),
      step,
      spec,
      passage: null,
    };
    attach(node);
    for (const child of kids.get(step.id) ?? []) addStep(child, node.id);
    // Fusion's list is the three searches' lists merged, so its passages are
    // already on the sky; its own readout says how many it kept.
    const top = step.output?.top;
    if (step.name !== "retrieval.fuse" && Array.isArray(top)) {
      top.forEach((item, i) => {
        if (!item || typeof item !== "object") return;
        const p = item as Record<string, unknown>;
        if (typeof p.source !== "string") return;
        const passage: Passage = {
          chunkId: String(p.chunk_id ?? `${step.id}-${i}`),
          source: p.source,
          score: typeof p.score === "number" ? p.score : null,
          rank: i + 1,
          wasRank: typeof p.was_rank === "number" ? p.was_rank + 1 : null,
          snippet: typeof p.snippet === "string" ? p.snippet : null,
        };
        attach({
          id: `${node.id}/p${i}`,
          kind: "passage",
          name: step.name,
          label: fileName(passage.source),
          depth: node.depth + 1,
          parent: node.id,
          children: [],
          channel: node.channel,
          step: null,
          spec: null,
          passage,
        });
      });
    }
  };

  // The first ring is the designed stages in their designed order, each filled
  // by the steps that ran under that name or left as a placeholder. Steps the
  // design does not know follow, so nothing a run recorded goes missing.
  const top = kids.get(null) ?? [];
  const topByName = new Map<string, TraceStep[]>();
  for (const s of top) topByName.set(s.name, [...(topByName.get(s.name) ?? []), s]);
  const ring: string[] = designed
    .filter((n) => !(NESTED[n.name] && specOf.has(NESTED[n.name])))
    .map((n) => n.name);
  for (const name of topByName.keys()) if (!ring.includes(name)) ring.push(name);

  for (const name of ring) {
    const ran = topByName.get(name);
    if (ran?.length) ran.forEach((s) => addStep(s, ROOT));
    else stage(name, ROOT);
  }

  let duration = 0;
  for (const s of steps) duration = Math.max(duration, s.ended_ms ?? s.started_ms);
  return { nodes, duration, template: false };
}

// -- state over time ------------------------------------------------------------

export type SkyState = NodeState | "hidden";

/** What a star shows at moment `t` of the run (`null`: as recorded).
 *  `live` marks a run still streaming, where a stage nobody has reached yet is
 *  waiting rather than skipped. */
export function stateAt(tree: RunTree, node: SkyNode, t: number | null, live: boolean): SkyState {
  if (node.kind === "root") {
    if (tree.template && !live) return "idle";
    if (t === null) return live ? "running" : "ok";
    return t >= tree.duration ? "ok" : "running";
  }
  if (node.kind === "stage") return tree.template || live || t !== null ? "idle" : "skipped";
  if (node.kind === "passage") {
    const parent = tree.nodes.get(node.parent!)!;
    return stateAt(tree, parent, t, live) === "ok" ? "ok" : "hidden";
  }
  const s = node.step!;
  if (t === null || s.status === "skipped") return t !== null && s.started_ms > t ? "idle" : s.status;
  if (s.started_ms > t) return "idle";
  if (s.ended_ms !== null && s.ended_ms <= t) return s.status === "running" ? "running" : s.status;
  return s.ended_ms === null && s.status !== "running" ? s.status : "running";
}

/** The number under a star's name. */
export function readout(node: SkyNode, state: SkyState): string {
  if (node.kind === "passage") {
    const p = node.passage!;
    return p.score !== null ? `#${p.rank}, ${p.score.toFixed(2)}` : `#${p.rank}`;
  }
  if (node.kind === "stage") return node.spec?.optional ? "optional" : "";
  if (!node.step || state === "idle" || state === "hidden") return "";
  const step = node.step;
  if (step.name === "tool.call") {
    const args = (step.input?.args ?? {}) as Record<string, unknown>;
    const asked = Object.values(args).find((v) => typeof v === "string") as string | undefined;
    if (asked) return `“${asked.length > 30 ? `${asked.slice(0, 29)}…` : asked}”`;
  }
  const head = headline(step.name, { state: state as NodeState, steps: [step], totalMs: step.duration_ms ?? 0 });
  return head || (step.duration_ms !== null ? formatMs(step.duration_ms) : "");
}

// -- layout -----------------------------------------------------------------------

export interface Polar {
  r: number;
  a: number;
}

export interface Layout {
  pos: Map<string, Polar>;
  /** Shown nodes, root first, each before its children: the reading order. */
  visible: string[];
  /** Radius of each ring, by depth. */
  rings: number[];
}

/** Where the circle starts and ends: a gap at twelve o'clock, so the start of
 *  the run and its end never touch and the ring names have somewhere to sit. */
export const GAP = 0.36;
const START = -Math.PI / 2 + GAP / 2;
const SPAN = Math.PI * 2 - GAP;

// The first ring leaves room for the question's own two-line label.
const BASE_RINGS = [0, 240, 375, 490, 590, 680, 770, 860];

export function layoutTree(tree: RunTree, collapsed: Set<string>): Layout {
  const { nodes } = tree;
  const open = (n: SkyNode) => (collapsed.has(n.id) ? [] : n.children);

  const weight = new Map<string, number>();
  const weigh = (id: string): number => {
    const n = nodes.get(id)!;
    const kids = open(n);
    const w = kids.length ? kids.reduce((sum, k) => sum + weigh(k), 0) : n.kind === "passage" ? 0.55 : 1;
    weight.set(id, w);
    return w;
  };
  weigh(ROOT);

  const angle = new Map<string, number>();
  const visible: string[] = [];
  const share = (id: string, from: number, to: number) => {
    angle.set(id, (from + to) / 2);
    visible.push(id);
    const kids = open(nodes.get(id)!);
    const total = kids.reduce((s, k) => s + weight.get(k)!, 0) || 1;
    let a = from;
    for (const k of kids) {
      const part = ((to - from) * weight.get(k)!) / total;
      share(k, a, a + part);
      a += part;
    }
  };

  // The first ring is damped, so the small stages are not squeezed into a
  // sliver beside a busy agent.
  visible.push(ROOT);
  angle.set(ROOT, -Math.PI / 2);
  const first = open(nodes.get(ROOT)!);
  const damped = first.map((k) => Math.pow(weight.get(k)!, 0.45));
  const total = damped.reduce((s, w) => s + w, 0) || 1;
  let a = START;
  first.forEach((k, i) => {
    const part = (SPAN * damped[i]) / total;
    share(k, a, a + part);
    a += part;
  });

  // Each ring is pushed out until its closest neighbours have room for their
  // names (or, for passages, for their points).
  const byDepth = new Map<number, string[]>();
  for (const id of visible) {
    const d = nodes.get(id)!.depth;
    byDepth.set(d, [...(byDepth.get(d) ?? []), id]);
  }
  const maxDepth = Math.max(...byDepth.keys());
  const rings = [0];
  for (let d = 1; d <= maxDepth; d++) {
    const ids = (byDepth.get(d) ?? []).sort((x, y) => angle.get(x)! - angle.get(y)!);
    let need = 0;
    for (let i = 0; i < ids.length - 1; i++) {
      const gap = angle.get(ids[i + 1])! - angle.get(ids[i])!;
      const both = nodes.get(ids[i])!.kind === "passage" && nodes.get(ids[i + 1])!.kind === "passage";
      const room = both ? 15 : d === 1 ? 112 : d === 2 ? 118 : 86;
      if (gap > 0) need = Math.max(need, room / gap);
    }
    const base = BASE_RINGS[d] ?? BASE_RINGS[BASE_RINGS.length - 1] + (d - BASE_RINGS.length + 1) * 95;
    rings.push(Math.min(2600, Math.max(base, rings[d - 1] + 95, need)));
  }

  const pos = new Map<string, Polar>();
  for (const id of visible) pos.set(id, { r: rings[nodes.get(id)!.depth], a: angle.get(id)! });
  return { pos, visible, rings };
}

/** The ring's name, from what is on it. */
export function ringName(tree: RunTree, layout: Layout, depth: number): string {
  if (depth === 1) return "stages";
  const on = layout.visible.map((id) => tree.nodes.get(id)!).filter((n) => n.depth === depth);
  if (on.length === 0) return "";
  if (on.every((n) => n.kind === "passage")) return "passages found";
  if (on.some((n) => n.name === "tool.call")) return "the agent's calls";
  if (on.some((n) => n.name.startsWith("retrieval."))) return "searches";
  return "steps";
}

/** Nodes worth opening by default: everything, unless a run returned so many
 *  passages that the outer ring would turn to dust. */
export function defaultCollapsed(tree: RunTree): Set<string> {
  let passages = 0;
  for (const n of tree.nodes.values()) if (n.kind === "passage") passages++;
  if (passages <= 64) return new Set();
  const folded = new Set<string>();
  for (const n of tree.nodes.values()) {
    if (n.children.some((c) => tree.nodes.get(c)!.kind === "passage")) folded.add(n.id);
  }
  return folded;
}

/** Every node that has children: the set that folds the sky to its stages. */
export function foldable(tree: RunTree, minDepth: number): Set<string> {
  const out = new Set<string>();
  for (const n of tree.nodes.values()) if (n.depth >= minDepth && n.children.length) out.add(n.id);
  return out;
}

/** Other searches that returned the same passage under the same call. */
export function samePassage(tree: RunTree, node: SkyNode): SkyNode[] {
  if (node.kind !== "passage") return [];
  const search = tree.nodes.get(node.parent!)!;
  const call = search.parent;
  const out: SkyNode[] = [];
  for (const n of tree.nodes.values()) {
    if (n === node || n.kind !== "passage" || n.passage!.chunkId !== node.passage!.chunkId) continue;
    if (tree.nodes.get(n.parent!)!.parent === call) out.push(n);
  }
  return out;
}

export function xy(p: Polar): [number, number] {
  return [Math.cos(p.a) * p.r, Math.sin(p.a) * p.r];
}
