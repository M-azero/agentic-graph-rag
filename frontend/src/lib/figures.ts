// Figures in exam questions, read from text.
//
// A question carries its figure as a few plain lines in a fenced block that say
// what is in the picture, and the page draws it (components/figures):
//
//   ```circuit             ```logic                  ```plot
//   V1 a 0 12 V            Y = (A AND B) OR NOT C    x: time (s)
//   R1 a b 1 kΩ            ```                       y: speed (m/s)
//   R2 b 0 2 kΩ                                      line: (0,0) (4,20) (10,20)
//   ```                                              ```
//
// The server reads the same lines to check the question's numbers
// (src/graphrag/exams/figures.py), so the two readers are kept in step:
// tests/unit/test_exam_figures.py compares the part names of both.
//
// Nothing here throws on bad input: a figure that cannot be read has `problems`.

export type FigureName = "circuit" | "logic" | "plot" | "network";

export const FIGURES: readonly string[] = ["circuit", "logic", "plot", "network"];

/** Where a figure that is still being written starts in `text`, or -1. Half a
 *  circuit is another circuit, so it is not drawn before its last line. */
export function unfinishedFigure(text: string): number {
  let fence = "";
  let start = -1;
  let at = 0;
  const all = text.split("\n");
  all.forEach((line, i) => {
    const [, ticks, name] = /^[ \t>]*(`{3,}|~{3,})[ \t]*(\w*)/.exec(line) ?? [];
    if (ticks && !fence) {
      fence = ticks;
      // On the last line its name may not be complete.
      if (i === all.length - 1 || FIGURES.includes(name.toLowerCase())) start = at;
    } else if (ticks && !name && ticks.startsWith(fence)) {
      fence = "";
      start = -1;
    }
    at += line.length + 1;
  });
  return start;
}

const MAX_LINES = 40;

// -- circuits -----------------------------------------------------------------

/** What a part is, from the letters its name starts with. */
const KINDS: [RegExp, string][] = [
  [/^LED/i, "led"],
  [/^(?:LAMP|LP\d)/i, "lamp"],
  [/^(?:LOAD|LDR)/i, "resistor"],
  [/^VM\d*$/i, "voltmeter"],
  [/^AM\d*$/i, "ammeter"],
  [/^VD\d*$/i, "dependent voltage source"],
  [/^ID\d*$/i, "dependent current source"],
  [/^(?:SW|S\d*$)/i, "switch"],
  [/^W\d*$/i, "wire"],
  [/^R/i, "resistor"],
  [/^C/i, "capacitor"],
  [/^L/i, "inductor"],
  [/^V/i, "voltage source"],
  [/^[EB]/i, "battery"],
  [/^I/i, "current source"],
  [/^D/i, "diode"],
  [/^Z/i, "impedance"],
  [/^F/i, "fuse"],
  [/^A/i, "ammeter"],
];

const GROUND = new Set(["0", "gnd", "ground", "ref"]);
const NODE = /^[A-Za-z0-9_+\-']{1,12}$/;
const NAME = /^[A-Za-z][A-Za-z0-9_]{0,11}$/;
const SETTING = /^(?:f|freq|frequency|w|ω|omega|title|note)\s*[:=]/i;
const BARE_UNIT = /^[pnuµμmkMG]?(?:V|A|Ω|[Oo]hms?|F|H)(?:\s|$)/;
const ALTERNATING = /\bHz\b|\brad\s*\/\s*s|∠|\b(?:cos|sin)\s*\(|\bAC\b/i;
const MAX_PARTS = 24;

/** One component with two ends. For a source `a` is its positive side; a
 *  current source drives current from `a`, through itself, to `b`. */
export interface Part {
  name: string;
  kind: string;
  a: string;
  b: string;
  value: string;
}

export interface Circuit {
  parts: Part[];
  /** Sources drawn as a sine wave. */
  ac: boolean;
  problems: string[];
}

export function partKind(name: string): string {
  return KINDS.find(([pattern]) => pattern.test(name))?.[1] ?? "box";
}

export function circuitNodes(circuit: Circuit): string[] {
  return [...new Set(circuit.parts.flatMap((p) => [p.a, p.b]))];
}

/** The node voltages are measured against: ground, or else the node most
 *  parts meet at, and of two alike the minus side of a source. */
export function referenceNode(circuit: Circuit): string {
  const nodes = circuitNodes(circuit);
  if (nodes.includes("0") || nodes.length === 0) return "0";
  const source = (p: Part) => p.kind === "voltage source" || p.kind === "battery";
  const meets = (n: string) =>
    circuit.parts.filter((p) => p.a === n || p.b === n).length +
    (circuit.parts.some((p) => source(p) && p.b === n) ? 0.5 : 0);
  return nodes.reduce((best, n) => (meets(n) > meets(best) ? n : best));
}

export function readCircuit(body: string): Circuit {
  const circuit: Circuit = { parts: [], ac: false, problems: [] };
  const names = new Set<string>();
  lines(body).forEach((raw, i) => {
    const line = raw.split(/\s(?:#|\/\/|;)/)[0].trim().replace(/^[-*]+|[-*]+$/g, "").trim();
    if (!line || /^(?:#|\/\/|;)/.test(line)) return;
    if (SETTING.test(line)) {
      if (/^(?:f|freq|frequency|w|ω|omega)\s*[:=]/i.test(line)) circuit.ac = true;
      return;
    }
    const words = line.replace(/,/g, " ").split(/\s+/);
    const name = words[0].replace(/:+$/, "");
    const kind = partKind(name);
    if (
      words.length < 3 ||
      !NAME.test(name) ||
      !words.slice(1, 3).every((w) => NODE.test(w)) ||
      (kind === "box" && !/^(?:[A-Z]|.*\d)/.test(name)) // a sentence
    ) {
      circuit.problems.push(`line ${i + 1} is not "name node node value"`);
      return;
    }
    const [a, b] = words.slice(1, 3).map((w) => (GROUND.has(w.toLowerCase()) ? "0" : w));
    if (a === b) {
      circuit.problems.push(`${name} has both ends on node ${a}`);
      return;
    }
    if (names.has(name.toLowerCase())) {
      circuit.problems.push(`${name} is used twice`);
      return;
    }
    names.add(name.toLowerCase());
    const value = words.slice(3).join(" ").slice(0, 40);
    if (/^\d+$/.test(b) && b !== "0" && BARE_UNIT.test(value)) {
      // In "V1 a 10 V" the 10 is no node.
      circuit.problems.push(`line ${i + 1} names one node, and a part joins two`);
      return;
    }
    circuit.parts.push({ name, kind, a, b, value });
    if (/source|battery/.test(kind) && ALTERNATING.test(value)) circuit.ac = true;
  });
  if (circuit.parts.length < 2) circuit.problems.push("a circuit needs at least two parts");
  if (circuit.parts.length > MAX_PARTS) circuit.problems.push("too many parts to draw");
  if (loose(circuit).length > 0) circuit.problems.push("not every part is connected");
  return circuit;
}

function loose(circuit: Circuit): string[] {
  const nodes = circuitNodes(circuit);
  const seen = new Set(nodes.slice(0, 1));
  const queue = [...seen];
  while (queue.length > 0) {
    const here = queue.pop();
    for (const p of circuit.parts) {
      const far = p.a === here ? p.b : p.b === here ? p.a : null;
      if (far !== null && !seen.has(far)) {
        seen.add(far);
        queue.push(far);
      }
    }
  }
  return nodes.filter((n) => !seen.has(n));
}

// -- logic --------------------------------------------------------------------

/** A signal's name, or a gate with its inputs. */
export type LogicNode = string | { gate: string; inputs: LogicNode[] };

export interface Logic {
  outputs: { name: string; tree: LogicNode }[];
  problems: string[];
}

const GATES = new Set(["AND", "OR", "NOT", "XOR", "NAND", "NOR", "XNOR"]);
const SYMBOLS: Record<string, string> = {
  "!": "NOT", "~": "NOT", "¬": "NOT", "&": "AND", "*": "AND", "·": "AND",
  "|": "OR", "+": "OR", "^": "XOR", "⊕": "XOR",
};
// OR, NOR bind loosest, then XOR, XNOR, then AND, NAND, then NOT.
const LEVELS = [["OR", "NOR"], ["XOR", "XNOR"], ["AND", "NAND"]];

function logicTokens(text: string): string[] | null {
  const token = /\s*(?:([A-Za-z][A-Za-z0-9_]{0,11})|([()'!~&|^+*·¬⊕]))/y;
  const out: string[] = [];
  while (text.slice(token.lastIndex).trim() !== "") {
    const match = token.exec(text);
    if (!match) return null;
    const word = match[1] ?? match[2];
    const gate = word.toUpperCase();
    out.push(GATES.has(gate) ? gate : SYMBOLS[word] ?? word);
  }
  return out;
}

function logicTree(tokens: string[]): LogicNode {
  let at = 0;
  const level = (n: number): LogicNode => {
    if (n === LEVELS.length) return unary();
    let left = level(n + 1);
    while (LEVELS[n].includes(tokens[at])) {
      const gate = tokens[at++];
      const right = level(n + 1);
      // One gate with three inputs, not two gates.
      const joins = typeof left !== "string" && left.gate === gate && /^(?:AND|OR|XOR)$/.test(gate);
      left = { gate, inputs: joins ? [...(left as { inputs: LogicNode[] }).inputs, right] : [left, right] };
    }
    return left;
  };
  const unary = (): LogicNode => {
    const token = tokens[at++];
    if (token === undefined) throw new Error("it ends too early");
    let node: LogicNode;
    if (token === "NOT") node = { gate: "NOT", inputs: [unary()] };
    else if (token === "(") {
      node = level(0);
      if (tokens[at++] !== ")") throw new Error("a bracket is not closed");
    } else if (GATES.has(token) || token === ")" || token === "'") {
      throw new Error(`unexpected "${token}"`);
    } else node = token;
    while (tokens[at] === "'") {
      at++; // A' is NOT A
      node = { gate: "NOT", inputs: [node] };
    }
    return node;
  };
  const tree = level(0);
  if (at < tokens.length) throw new Error(`unexpected "${tokens[at]}"`);
  return tree;
}

export function readLogic(body: string): Logic {
  const logic: Logic = { outputs: [], problems: [] };
  lines(body).forEach((raw, i) => {
    const line = raw.trim().replace(/^-+|-+$/g, "").trim();
    if (!line || /^(?:#|\/\/)/.test(line)) return;
    const equals = line.indexOf("=");
    const name = line.slice(0, Math.max(0, equals)).trim();
    if (equals < 0 || !NAME.test(name) || GATES.has(name.toUpperCase())) {
      logic.problems.push(`line ${i + 1} is not "output = expression"`);
      return;
    }
    const tokens = logicTokens(line.slice(equals + 1));
    try {
      if (!tokens?.length) throw new Error("it is not a logic expression");
      logic.outputs.push({ name, tree: logicTree(tokens) });
    } catch (err) {
      logic.problems.push(`line ${i + 1}: ${err instanceof Error ? err.message : "unreadable"}`);
    }
  });
  if (logic.outputs.length === 0 && logic.problems.length === 0) {
    logic.problems.push("no output is given");
  }
  return logic;
}

/** "(A AND B) OR NOT C", for whoever cannot see the drawing. */
export function logicText(node: LogicNode, inside = false): string {
  if (typeof node === "string") return node;
  if (node.gate === "NOT") return `NOT ${logicText(node.inputs[0], true)}`;
  const text = node.inputs.map((n) => logicText(n, true)).join(` ${node.gate} `);
  return inside ? `(${text})` : text;
}

// -- plots --------------------------------------------------------------------

export interface Series {
  form: "line" | "curve" | "points" | "bars";
  label: string;
  /** Where each value sits on the x axis; for bars, by position. */
  points: { x: number; y: number; name?: string }[];
}

export interface Plot {
  x: string;
  y: string;
  title: string;
  series: Series[];
  problems: string[];
}

const SERIES = /^(line|curve|points|bars)\b\s*([^:]*):\s*(.+)$/i;
const AXIS = /^(x|y|title)\s*:\s*(.+)$/i;
const NUMBER = "[+\\-−]?\\d+(?:\\.\\d+)?";

const float = (text: string) => parseFloat(text.replace("−", "-"));

export function readPlot(body: string): Plot {
  const plot: Plot = { x: "", y: "", title: "", series: [], problems: [] };
  lines(body).forEach((raw, i) => {
    const line = raw.trim();
    if (!line || /^(?:#|\/\/)/.test(line)) return;
    const axis = AXIS.exec(line);
    if (axis) {
      plot[axis[1].toLowerCase() as "x" | "y" | "title"] = axis[2].trim().slice(0, 80);
      return;
    }
    const series = SERIES.exec(line);
    if (!series) {
      plot.problems.push(`line ${i + 1} is not an axis or a series`);
      return;
    }
    const form = series[1].toLowerCase() as Series["form"];
    const [data, note = ""] = series[3].split(/\s(?:\/\/|#)(.*)/); // "line: (0,40) (9,4) // demand"
    const points =
      form === "bars"
        ? [...data.matchAll(new RegExp(`([^,:=]+?)\\s*[=: ]\\s*(${NUMBER})\\s*(?:,|$)`, "g"))].map(
            (m, at) => ({ x: at, y: float(m[2]), name: m[1].trim().slice(0, 24) }),
          )
        : [...data.matchAll(new RegExp(`\\(\\s*(${NUMBER})\\s*[,;]\\s*(${NUMBER})\\s*\\)`, "g"))].map(
            (m) => ({ x: float(m[1]), y: float(m[2]) }),
          );
    if (points.length < 2) {
      plot.problems.push(`line ${i + 1} needs at least two points`);
      return;
    }
    const label = (series[2].trim() || note.trim()).slice(0, 40);
    plot.series.push({ form, label, points: points.slice(0, 200) });
  });
  if (plot.series.length === 0 && plot.problems.length === 0) plot.problems.push("nothing is plotted");
  if (plot.series.length > 0 && !(plot.x && plot.y)) plot.problems.push("both axes need a name");
  return plot;
}

// -- networks -----------------------------------------------------------------

/** Its label is a weight or, in a state diagram, what moves it from one state
 *  to the next. */
export interface Edge {
  a: string;
  b: string;
  label: string;
  directed: boolean;
}

export interface Network {
  edges: Edge[];
  /** Nodes on a line of their own: a tree with one key in it. */
  alone: string[];
  start: string;
  problems: string[];
}

const EDGE =
  /^([A-Za-z0-9_]{1,12})\s*(->|→|--|-|–|—)\s*([A-Za-z0-9_]{1,12})(?:\s*[:,]\s*|\s+|$)([^\s].{0,15})?$/;
const NOBODY = /^(?:null|none|nil|empty)$/i; // "7 -> null": no child
const START = /^(?:start|from|source)\s*[:=]\s*([A-Za-z0-9_]{1,12})\s*$/i;
const ALONE = /^(?:[A-Za-z]{1,2}|[A-Za-z]?\d{1,4})$/;
const MAX_EDGES = 30;

export function networkNodes(network: Network): string[] {
  return [...new Set([...network.edges.flatMap((e) => [e.a, e.b]), ...network.alone])];
}

const SIDE = /^(left|right)\b/i;

/** Which child of its node a branch leads to, when its label says so. */
export function sideOf(edge: Edge): "left" | "right" | "" {
  return (SIDE.exec(edge.label)?.[1].toLowerCase() ?? "") as "left" | "right" | "";
}

/** The branches below each node when the network is a tree: every link leads
 *  down from a node to one below it, and all of them hang from one root. */
export function readTree(network: Network): { root: string; below: Map<string, Edge[]> } | null {
  const { edges, start } = network;
  const bare = edges.every((e) => !e.label || sideOf(e));
  // Weights without a direction are a network, and so is a state diagram, which
  // has a start, also when there is no way round in them.
  if (!bare && (start || edges.some((e) => !e.directed))) return null;
  const names = networkNodes(network);
  const above = new Map(edges.map((e) => [e.b, e.a]));
  const roots = names.filter((n) => !above.has(n));
  if (roots.length !== 1 || above.size !== edges.length || (start && start !== roots[0])) return null;
  const below = new Map(names.map((n) => [n, edges.filter((e) => e.a === n)]));
  const reached = [roots[0]];
  for (const node of reached) reached.push(...below.get(node)!.map((e) => e.b));
  return reached.length === names.length ? { root: roots[0], below } : null;
}

export function readNetwork(body: string): Network {
  const network: Network = { edges: [], alone: [], start: "", problems: [] };
  const other = new Map<string, "left" | "right">(); // the side of an only child
  lines(body).forEach((raw, i) => {
    const line = raw.trim();
    if (!line || /^(?:#|\/\/)/.test(line)) return;
    const start = START.exec(line);
    if (start) {
      network.start = start[1];
      return;
    }
    if (ALONE.test(line)) {
      network.alone.push(line);
      return;
    }
    const edge = EDGE.exec(line);
    const directed = edge !== null && (edge[2] === "->" || edge[2] === "→");
    if (!edge || (edge[1] === edge[3] && !directed)) {
      network.problems.push(`line ${i + 1} is not "A - B 4"`);
      return;
    }
    const read = { a: edge[1], b: edge[3], label: (edge[4] ?? "").trim(), directed };
    if (/^[-→]/.test(read.label) && !/^[-−]\d+(?:\.\d+)?$/.test(read.label)) {
      network.problems.push(`line ${i + 1} holds more than one link`);
    } else if (directed && NOBODY.test(read.b)) {
      const first = !network.edges.some((e) => e.a === read.a);
      other.set(read.a, (sideOf(read) || (first ? "left" : "right")) === "left" ? "right" : "left");
    } else network.edges.push(read);
  });
  for (const [node, side] of other) {
    const kids = network.edges.filter((e) => e.a === node);
    if (kids.length === 1) kids[0].label ||= side;
  }
  sides(network);
  if (networkNodes(network).length === 0) network.problems.push("a network needs at least one edge");
  if (network.edges.length > MAX_EDGES) network.problems.push("too many edges to draw");
  return network;
}

/** The side of an only child that its line does not say. In a search tree the
 *  keys say it: 85 below 92 is on the left. */
function sides(network: Network): void {
  const below = [...(readTree(network)?.below.values() ?? [])].filter((kids) => kids.length);
  const ordered = below.every((kids) => {
    const keys = [kids[0].b, kids[0].a, ...kids.slice(1).map((e) => e.b)].map(Number);
    return keys.every((key, i) => Number.isFinite(key)
      && (kids.length === 1 || i === 0 || key > keys[i - 1]));
  });
  if (!ordered) return;
  for (const [only, another] of below) {
    if (!another) only.label ||= Number(only.b) < Number(only.a) ? "left" : "right";
  }
}

function lines(body: string): string[] {
  return body.trim().split("\n").slice(0, MAX_LINES);
}
