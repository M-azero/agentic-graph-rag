// One question's run, replayed for the landing page.
//
// The page has no backend to ask, so it plays back a fixed run through the
// same components the app draws a live one with — the run strip and the
// nebula diagram read these steps exactly as they read the server's. The
// documents in it (a product catalogue, a company history) are the demo's
// own; nothing here claims to be a customer or a measurement.

import type { PipelineGraph, TraceStep } from "../api";

export const DEMO_QUESTION = "Who founded the company that makes the Pallet Pilot?";

export const DEMO_ANSWER =
  "Ana Ruiz founded Nordlicht Robotics, the company that makes the Pallet Pilot.";

export const DEMO_SOURCES = [
  { file: "product-catalog.pdf", channel: "halpha" as const },
  { file: "company-history.docx", channel: "oiii" as const },
];

interface Spec {
  id: string;
  parent?: string;
  name: string;
  label: string;
  from: number;
  to: number;
  output?: Record<string, unknown>;
}

// Milliseconds from the moment the question is sent.
const SPECS: Spec[] = [
  { id: "s1", name: "guard.input", label: "Input guard", from: 0, to: 260 },
  { id: "s0", name: "route", label: "Router", from: 0, to: 240, output: { route: "documents" } },
  { id: "s2", name: "gate.probe", label: "Relevance gate", from: 260, to: 900, output: { top_score: 0.82 } },
  { id: "s3", name: "agent.run", label: "Agent", from: 900, to: 5600 },
  { id: "s4", parent: "s3", name: "tool.call", label: "Tool", from: 1300, to: 2700, output: { tool: "hybrid_search" } },
  { id: "s5", parent: "s4", name: "retrieval.vector", label: "Vector search", from: 1400, to: 1950, output: { results: 12 } },
  { id: "s6", parent: "s4", name: "retrieval.graph", label: "Graph-augmented search", from: 1400, to: 2250, output: { results: 7 } },
  { id: "s7", parent: "s4", name: "retrieval.keyword", label: "Keyword search", from: 1400, to: 1750, output: { results: 3 } },
  { id: "s8", parent: "s4", name: "retrieval.fuse", label: "RRF fusion", from: 2250, to: 2350, output: { candidates: 18 } },
  { id: "s9", parent: "s4", name: "retrieval.rerank", label: "Rerank", from: 2350, to: 2700, output: { results: 6 } },
  { id: "s10", name: "check.citations", label: "Citation check", from: 5600, to: 5750 },
  { id: "s11", name: "guard.output", label: "Output guard", from: 5750, to: 6250 },
  { id: "s12", name: "billing", label: "Metering", from: 6250, to: 6300, output: { input_tokens: 7412, output_tokens: 61 } },
];

/** When the answer's words start and stop arriving. */
export const DEMO_WRITE = { from: 2900, to: 5400 };
export const DEMO_END = 6300;

/** The run as the server would have sent it by `t` ms in. */
export function demoSteps(t: number): TraceStep[] {
  return SPECS.filter((s) => s.from <= t).map((s) => {
    const done = t >= s.to;
    return {
      id: s.id,
      parent_id: s.parent ?? null,
      name: s.name,
      label: s.label,
      kind: "",
      status: done ? "ok" : "running",
      started_ms: s.from,
      ended_ms: done ? s.to : null,
      duration_ms: done ? s.to - s.from : null,
      input: {},
      output: done ? (s.output ?? {}) : {},
      meta: {},
      error: null,
    };
  });
}

/** The answer as it would be on screen by `t` ms in. */
export function demoText(t: number): string {
  if (t < DEMO_WRITE.from) return "";
  const share = Math.min(1, (t - DEMO_WRITE.from) / (DEMO_WRITE.to - DEMO_WRITE.from));
  // Whole words, as tokens arrive.
  const words = DEMO_ANSWER.split(" ");
  return words.slice(0, Math.ceil(share * words.length)).join(" ");
}

const node = (name: string, label: string, summary: string, optional = false) => ({
  name,
  label,
  kind: "",
  source: "",
  summary,
  repeats: false,
  optional,
});

/** The query pipeline, as `/trace/pipelines` describes it. */
export const DEMO_GRAPH: PipelineGraph = {
  pipeline: "query",
  nodes: [
    node("guard.input", "Input guard", "Screens the question for prompt injection and pasted secrets before anything is spent."),
    node("route", "Router", "Decides what kind of message this is. Small talk gets a short reply and unrelated requests a polite no; questions for your documents go on.", true),
    node("gate.probe", "Relevance gate", "One probe search. If nothing in your documents scores 0.5 or more, the question is refused without a model call."),
    node("agent.run", "Agent", "The model reads the question, chooses which searches to run, then writes the answer."),
    node("tool.call", "Tool", "One of nine tools: hybrid search, graph neighbours, subgraph expansion, entity lookup, comparison and more."),
    node("retrieval.vector", "Vector search", "Passages close in meaning to the question."),
    node("retrieval.graph", "Graph search", "Entities named in the question, the passages that mention them, and their neighbours in the graph."),
    node("retrieval.keyword", "Keyword search", "Passages that contain the exact words."),
    node("retrieval.fuse", "Fusion", "The three ranked lists merged into one by reciprocal rank fusion."),
    node("retrieval.rerank", "Rerank", "Candidates reordered by how well they answer the question."),
    node("check.citations", "Citation check", "Which sources the answer cited, and whether any citation was invented."),
    node("guard.output", "Output guard", "Personal data, groundedness and prompt leaks. It can withhold or rewrite the answer."),
    node("answer.repair", "Grounding repair", "When the guard finds statements your documents don't support, they are corrected or removed, and the answer is checked again.", true),
    node("billing", "Metering", "Prompt and completion tokens across every model call in the run."),
  ],
  edges: [
    { from: "guard.input", to: "gate.probe" },
    { from: "route", to: "gate.probe" },
    { from: "route", to: "guard.output" },
    { from: "gate.probe", to: "agent.run" },
    { from: "agent.run", to: "tool.call" },
    { from: "tool.call", to: "retrieval.vector" },
    { from: "tool.call", to: "retrieval.graph" },
    { from: "tool.call", to: "retrieval.keyword" },
    { from: "retrieval.vector", to: "retrieval.fuse" },
    { from: "retrieval.graph", to: "retrieval.fuse" },
    { from: "retrieval.keyword", to: "retrieval.fuse" },
    { from: "retrieval.fuse", to: "retrieval.rerank" },
    { from: "retrieval.rerank", to: "agent.run" },
    { from: "agent.run", to: "check.citations" },
    { from: "check.citations", to: "guard.output" },
    { from: "guard.output", to: "billing" },
    { from: "guard.output", to: "answer.repair" },
    { from: "answer.repair", to: "billing" },
  ],
};
