// A chat run, folded into the stations of its run strip.
//
// The inspector draws every block of the pipeline; a chat turn only needs the
// path one question took, left to right in the order a reader would tell it:
// screened, judged relevant, the agent searched (three legs, in their three
// emission colours), the results were fused and reranked, reviewed, cited,
// guarded. Each station collapses the trace steps that belong to it.

import type { TraceStep } from "../api";
import { channelOf, type Channel } from "./nebula";
import { headline, runStateByNode, type NodeRun, type NodeState } from "./pipeline";

export interface Station {
  id: string;
  label: string;
  /** What a reader is told the station does, for its tooltip. */
  about: string;
  channel: Channel;
  state: NodeState;
  /** The number worth showing on its face ("12 hits", "top 0.82"). */
  readout: string;
  ms: number;
  calls: number;
}

interface Spec {
  id: string;
  label: string;
  about: string;
  channel: Channel;
  nodes: string[];
}

const SPECS: Spec[] = [
  { id: "screen", label: "Screen", about: "Input guard: checks the question before anything is spent.", channel: "star", nodes: ["guard.input"] },
  { id: "route", label: "Route", about: "Small talk is answered here and unrelated requests declined; questions for your documents go on.", channel: "star", nodes: ["route"] },
  { id: "gate", label: "Relevance", about: "Is this covered by your documents at all? One probe search decides.", channel: "star", nodes: ["gate.probe"] },
  { id: "agent", label: "Agent", about: "Reads the question and chooses which searches to run.", channel: "star", nodes: ["agent.run", "review.research", "tool.call"] },
  { id: "vector", label: "Meaning", about: "Vector search: passages close in meaning.", channel: "oiii", nodes: ["retrieval.vector"] },
  { id: "graph", label: "Connections", about: "Graph search: passages linked through the entities they mention.", channel: "halpha", nodes: ["retrieval.graph"] },
  { id: "keyword", label: "Exact terms", about: "Keyword search: passages containing the exact words.", channel: "sii", nodes: ["retrieval.keyword"] },
  { id: "fuse", label: "Fuse", about: "The three result lists merged into one (reciprocal rank fusion).", channel: "star", nodes: ["retrieval.fuse"] },
  { id: "rerank", label: "Rerank", about: "Candidates ordered by how well they actually answer the question.", channel: "star", nodes: ["retrieval.rerank"] },
  { id: "review", label: "Review", about: "A critic checks the draft; it can widen the search or revise.", channel: "star", nodes: ["review.check", "review.widen", "review.revise", "review.finalize"] },
  { id: "cite", label: "Cite", about: "Checks every citation against what was actually retrieved.", channel: "star", nodes: ["check.citations"] },
  { id: "guard", label: "Guard", about: "Output guard: personal data, groundedness, leaks. Corrects unsupported statements; withholds harm.", channel: "star", nodes: ["guard.output", "answer.repair"] },
];

// Exam work goes round the agent: examiners write a paper and solve it again,
// mark the answers to one, or explain a question of it.
const EXAM: Spec[] = [
  { id: "plan", label: "Plan", about: "Reads the past papers and the course, and decides what each question will ask.", channel: "star", nodes: ["paper.plan"] },
  { id: "write", label: "Write", about: "Each question is written with its worked solution, from the passages that teach its method.", channel: "star", nodes: ["paper.write"] },
  { id: "check", label: "Solve again", about: "A second examiner solves every question from scratch. Mistakes are corrected, and a question they can't agree on is written again.", channel: "star", nodes: ["paper.check"] },
  { id: "mark", label: "Mark", about: "Your answers against the worked solution, method and result separately.", channel: "star", nodes: ["paper.mark"] },
  { id: "explain", label: "Explain", about: "A hint, a step or the whole solution, from the solution and the passages behind it.", channel: "star", nodes: ["paper.explain"] },
];

/** The stations of each kind of exam work, in order. */
const WORK: Record<string, string[]> = {
  paper: ["screen", "route", "gate", "plan", "vector", "graph", "keyword", "write", "check", "guard"],
  mark: ["screen", "route", "mark", "guard"],
  explain: ["screen", "route", "vector", "graph", "keyword", "explain", "guard"],
};

/** What kind of exam work a run is: known from its command, or else from the
 *  first thing the examiners do. */
function workOf(steps: TraceStep[], command?: string): string[] | undefined {
  if (command && ["mock", "test", "solve"].includes(command)) return WORK.paper;
  if (command === "mark" || steps.some((s) => s.name === "paper.mark")) return WORK.mark;
  if (steps.some((s) => s.name === "paper.explain")) return WORK.explain;
  return steps.some((s) => s.name.startsWith("paper.")) ? WORK.paper : undefined;
}

/** The readout of a station that was still working when the run was stopped. */
export const STOPPED = "stopped";

const RANK: Record<NodeState, number> = { error: 4, running: 3, ok: 2, skipped: 1, idle: 0 };

/** Retrieval the relevance gate ran belongs to the gate, not to the agent's
 *  search — otherwise the three legs would light up before the agent starts,
 *  and the strip would read backwards. */
function ownerOf(step: TraceStep, byId: Map<string, TraceStep>): string {
  let parent = step.parent_id ? byId.get(step.parent_id) : undefined;
  while (parent) {
    if (parent.name === "gate.probe") return "gate.probe";
    parent = parent.parent_id ? byId.get(parent.parent_id) : undefined;
  }
  return step.name;
}

export function stations(steps: TraceStep[], finished: boolean, command?: string): Station[] {
  const byId = new Map(steps.map((s) => [s.id, s]));
  const owned = steps.map((s) => ({ ...s, name: ownerOf(s, byId) }));
  const work = workOf(steps, command);
  if (work) {
    const all = [...SPECS, ...EXAM];
    return fold(work.map((id) => all.find((spec) => spec.id === id)!), owned, finished);
  }
  const reviewed = steps.some((s) => s.name.startsWith("review."));
  return fold(
    SPECS.filter((spec) => spec.id !== "review" || reviewed),
    owned,
    finished,
  );
}

// An ingest, told the same way: read the file, cut it into passages, then the
// two halves of the index — vectors (OIII, the meaning leg) and the knowledge
// graph (H-alpha, the connections leg).
const INGEST: Spec[] = [
  { id: "read", label: "Read", about: "The file is opened and its text extracted.", channel: "star", nodes: ["ingest.load"] },
  { id: "chunk", label: "Chunk", about: "The text is cut into passages that can be searched.", channel: "star", nodes: ["ingest.chunk"] },
  { id: "embed", label: "Embed", about: "Each passage becomes a vector, so it can be found by meaning.", channel: "oiii", nodes: ["ingest.embed"] },
  { id: "store", label: "Store", about: "Passages are written to the vector index and the graph.", channel: "oiii", nodes: ["ingest.vector_upsert", "ingest.graph_chunks", "ingest.link_sequence"] },
  { id: "extract", label: "Extract", about: "The model reads each passage for the people, things and ideas in it.", channel: "halpha", nodes: ["ingest.extract"] },
  { id: "link", label: "Connect", about: "Entities are merged, linked and grouped into communities.", channel: "halpha", nodes: ["ingest.graph_write", "ingest.resolve_entities", "ingest.communities"] },
];

export function ingestStations(steps: TraceStep[], finished: boolean): Station[] {
  return fold(INGEST, steps, finished);
}

function fold(specs: Spec[], steps: TraceStep[], finished: boolean): Station[] {
  const runs = runStateByNode(steps);
  return specs.map((spec) => {
    const parts = spec.nodes.map((n) => [n, runs[n]] as const).filter(([, r]) => r);
    // Never reached: still to come while the run goes on, passed over once it
    // has finished. Reached: the loudest of its calls wins — a failure, then
    // "still running", and `skipped` only when every call was skipped.
    let state: NodeState = parts.length || finished ? "skipped" : "idle";
    let ms = 0;
    let calls = 0;
    let readout = "";
    for (const [node, run] of parts as [string, NodeRun][]) {
      if (RANK[run.state] > RANK[state]) state = run.state;
      ms += run.totalMs;
      calls += run.steps.length;
      readout = headline(node, run) || readout;
    }
    if (finished && state === "running") {
      state = "idle"; // it is over, so nothing twinkles any more
      readout = STOPPED;
    }
    return { id: spec.id, label: spec.label, about: spec.about, channel: spec.channel, state, readout, ms, calls };
  });
}

/** Tokens the run cost, read off its metering step. */
export function tokensOf(steps: TraceStep[]): number | null {
  const bill = [...steps].reverse().find((s) => s.name === "billing");
  if (!bill) return null;
  const i = bill.output?.input_tokens;
  const o = bill.output?.output_tokens;
  // Not settled yet: no figure is better than a "0 tokens" that is wrong.
  if (typeof i !== "number" && typeof o !== "number") return null;
  return (typeof i === "number" ? i : 0) + (typeof o === "number" ? o : 0);
}

/** Wall time of the run so far, from the first step's start to the last end. */
export function spanOf(steps: TraceStep[]): number {
  return Math.max(0, ...steps.map((s) => s.ended_ms ?? s.started_ms ?? 0));
}

export { channelOf };

/** How many questions the exam paper being written will have, once planned. */
export function plannedQuestions(steps: TraceStep[] = []): number | undefined {
  const planned = steps.find((s) => s.name === "paper.plan")?.output?.questions;
  return typeof planned === "number" ? planned : undefined;
}
