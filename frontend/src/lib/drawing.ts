// Where everything in an exam figure goes. Plain geometry, no markup: the
// components in components/figures turn it into SVG.

import {
  circuitNodes,
  networkNodes,
  readTree,
  referenceNode,
  sideOf,
  type Circuit,
  type Edge,
  type LogicNode,
  type Network,
  type Part,
} from "./figures";

export interface Point {
  x: number;
  y: number;
}

/** About how wide a label is drawn at `size` pixels. Close enough to keep
 *  labels apart: nothing is clipped to it. */
export function textWidth(text: string, size = 13): number {
  let units = 0;
  for (const c of text) units += /[ilj.,:;'|()! ]/.test(c) ? 0.34 : /[mwMWΩ%@]/.test(c) ? 0.92 : 0.6;
  return units * size;
}

/** Every order of a few things. */
function* orders<T>(items: T[]): Generator<T[]> {
  if (items.length <= 1) {
    yield items;
    return;
  }
  for (let i = 0; i < items.length; i++) {
    for (const rest of orders([...items.slice(0, i), ...items.slice(i + 1)])) yield [items[i], ...rest];
  }
}

/** The cheapest order. Every one is tried for a few items; for more, swaps
 *  from the given order until none helps. */
function best<T>(items: T[], cost: (order: T[]) => number): T[] {
  if (items.length <= 7) {
    let found = items;
    let least = Infinity;
    for (const order of orders(items)) {
      const c = cost(order);
      if (c < least - 1e-9) [found, least] = [order, c];
    }
    return found;
  }
  let order = [...items];
  let least = cost(order);
  for (let pass = 0; pass < 12; pass++) {
    let better = false;
    for (let i = 0; i < order.length; i++) {
      for (let j = i + 1; j < order.length; j++) {
        const next = [...order];
        [next[i], next[j]] = [next[j], next[i]];
        const c = cost(next);
        if (c < least - 1e-9) {
          [order, least, better] = [next, c, true];
        }
      }
    }
    if (!better) break;
  }
  return order;
}

/** How many pairs of spans cross: each starts inside the other. */
function crossings(spans: number[][]): number {
  let count = 0;
  spans.forEach(([p, q], i) => {
    for (const [r, s] of spans.slice(i + 1)) {
      if ((p < r && r < q && q < s) || (r < p && p < s && s < q)) count++;
    }
  });
  return count;
}

// -- circuits -----------------------------------------------------------------
//
// Drawn the way a lecturer does: ground along the bottom, every other node
// along the top, parts to ground hanging between them, parts from one node to
// the next on the top line. A part that skips a node, or a second one between
// the same two, goes on a line of its own above.

export interface PlacedPart {
  part: Part;
  /** The ends its leads reach: `from` is the part's first node. */
  from: Point;
  to: Point;
  vertical: boolean;
}

export interface CircuitDrawing {
  width: number;
  height: number;
  parts: PlacedPart[];
  wires: [Point, Point][];
  /** Where three or more things meet. */
  dots: Point[];
  /** Ends with nothing on them: the terminals a question asks about. */
  terminals: Point[];
  names: (Point & { text: string })[];
  ground: Point | null;
}

const TRACK = 64;
const DROP = 124;
/** From the middle of an upright part to its label. */
export const LABEL_GAP = 24;

/** Its two lines: "R1" and "1 kΩ". */
export function partLabel(part: Part): { name: string; value: string } {
  const value = part.value
    .replace(/\bohms?\b/gi, "Ω")
    .replace(/(\d\s*[kM]?)\s*ohms?\b/gi, "$1Ω")
    .replace(/\bu(?=[AVFHWs]\b)/g, "μ")
    .trim();
  return part.kind === "wire" ? { name: "", value: "" } : { name: part.name, value };
}

function labelWidth(part: Part): number {
  const { name, value } = partLabel(part);
  return Math.max(textWidth(name), textWidth(value));
}

export function placeCircuit(circuit: Circuit): CircuitDrawing {
  const ref = referenceNode(circuit);
  const tops = circuitNodes(circuit).filter((n) => n !== ref);
  const hanging = (n: string) =>
    circuit.parts.filter((p) => (p.a === n && p.b === ref) || (p.b === n && p.a === ref));
  const across = circuit.parts.filter((p) => p.a !== ref && p.b !== ref);

  // Parts between neighbours draw best, then the order the question gives.
  const source = circuit.parts.find((p) => /voltage|battery/.test(p.kind)) ?? circuit.parts[0];
  const first = source.a === ref ? source.b : source.a;
  const order = best(tops, (nodes) => {
    const at = new Map(nodes.map((n, i) => [n, i]));
    const spans = across.map((p) => [at.get(p.a)!, at.get(p.b)!].sort((i, j) => i - j));
    const skipped = spans.reduce((s, [i, j]) => s + j - i - 1, 0);
    const moved = nodes.reduce((s, n, i) => s + Math.abs(tops.indexOf(n) - i), 0);
    return 30 * crossings(spans) + 10 * skipped + 2 * (at.get(first) ?? 0) + 0.1 * moved;
  });
  const at = new Map(order.map((n, i) => [n, i]));

  // Which part runs on the top line between each pair of neighbours.
  const inLine = new Map<number, Part>();
  const above: Part[] = [];
  for (const p of across) {
    const left = Math.min(at.get(p.a)!, at.get(p.b)!);
    const next = Math.abs(at.get(p.a)! - at.get(p.b)!) === 1;
    if (next && !inLine.has(left)) inLine.set(left, p);
    else above.push(p);
  }

  // Columns, left to right: one for each part that hangs from a node.
  const room = (p: Part) => LABEL_GAP + labelWidth(p) + 26;
  const columns: number[][] = [];
  let edge = 30; // where the next column may start
  let last = 30;
  order.forEach((n, i) => {
    const between = i > 0 ? inLine.get(i - 1) : undefined;
    const beside = above.filter(
      (p) => Math.max(at.get(p.a)!, at.get(p.b)!) === i && Math.min(at.get(p.a)!, at.get(p.b)!) === i - 1,
    );
    const gap = i === 0 ? 0 : Math.max(84, ...[between, ...beside].map((p) => (p ? labelWidth(p) + 44 : 0)));
    const xs = [Math.max(last + gap, edge)];
    const parts = hanging(n);
    for (let k = 1; k < parts.length; k++) xs.push(xs[k - 1] + Math.max(64, room(parts[k - 1])));
    last = xs[xs.length - 1];
    edge = parts.length > 0 ? last + Math.max(64, room(parts[parts.length - 1])) : last;
    columns.push(xs);
  });

  // The lines above: the shortest spans lowest, each where there is room.
  const spans = above
    .map((part) => {
      const [i, j] = [at.get(part.a)!, at.get(part.b)!].sort((p, q) => p - q);
      return { part, i, j, x1: columns[i][columns[i].length - 1], x2: columns[j][0], level: 0 };
    })
    .sort((p, q) => p.x2 - p.x1 - (q.x2 - q.x1));
  for (const span of spans) {
    const clash = (level: number) =>
      spans.some((o) => o !== span && o.level === level && o.x1 < span.x2 && span.x1 < o.x2);
    span.level = 1;
    while (clash(span.level)) span.level++;
  }
  const levels = Math.max(0, ...spans.map((s) => s.level));

  // Parts along the top carry their labels above them.
  const top = (inLine.size > 0 ? 52 : levels > 0 ? 40 : 26) + levels * TRACK;
  const bottom = top + DROP;
  const parts: PlacedPart[] = [];
  // Each wire knows its node, so that two lines that only cross are not joined.
  const wires: { node: string; from: Point; to: Point }[] = [];

  const place = (part: Part, startNode: string, start: Point, end: Point, vertical: boolean) => {
    const forward = part.a === startNode;
    parts.push({ part, from: forward ? start : end, to: forward ? end : start, vertical });
  };
  const downs: number[] = [];
  order.forEach((n, i) => {
    const xs = columns[i];
    if (xs.length > 1) wires.push({ node: n, from: { x: xs[0], y: top }, to: { x: last_(xs), y: top } });
    hanging(n).forEach((p, k) => {
      downs.push(xs[k]);
      place(p, n, { x: xs[k], y: top }, { x: xs[k], y: bottom }, true);
    });
    const part = inLine.get(i);
    if (part) place(part, n, { x: last_(xs), y: top }, { x: columns[i + 1][0], y: top }, false);
  });
  const risers = new Map<string, { node: string; x: number; y: number }>();
  for (const s of spans) {
    const y = top - s.level * TRACK;
    for (const [i, x] of [[s.i, s.x1], [s.j, s.x2]] as const) {
      const key = `${i}:${x}`;
      risers.set(key, { node: order[i], x, y: Math.min(y, risers.get(key)?.y ?? y) });
    }
    place(s.part, order[s.i], { x: s.x1, y }, { x: s.x2, y }, false);
  }
  for (const r of risers.values()) {
    wires.push({ node: r.node, from: { x: r.x, y: top }, to: { x: r.x, y: r.y } });
  }
  downs.sort((p, q) => p - q);
  if (downs.length > 1) {
    wires.push({ node: ref, from: { x: downs[0], y: bottom }, to: { x: last_(downs), y: bottom } });
  }
  const ground = ref === "0" ? { x: downs[0], y: bottom } : null;
  const { dots, terminals } = joints(parts, wires, ground);

  return {
    width: Math.max(edge, last + 30),
    height: bottom + (ground ? 30 : 26),
    parts,
    wires: wires.map((w) => [w.from, w.to]),
    dots,
    terminals,
    names: [
      ...order.map((n, i) => ({ text: n, x: columns[i][0] - 7, y: top - 8 })),
      ...(ground ? [] : [{ text: ref, x: downs[0] - 7, y: bottom + 16 }]),
    ],
    ground,
  };
}

const last_ = (xs: number[]) => xs[xs.length - 1];

function joints(
  parts: PlacedPart[],
  wires: { from: Point; to: Point }[],
  ground: Point | null,
): { dots: Point[]; terminals: Point[] } {
  const ends = [...parts, ...wires].flatMap((l) => [l.from, l.to]);
  if (ground) ends.push(ground);
  const same = (p: Point, q: Point) => p.x === q.x && p.y === q.y;
  const passes = (w: { from: Point; to: Point }, p: Point) =>
    !same(w.from, p) &&
    !same(w.to, p) &&
    p.x >= Math.min(w.from.x, w.to.x) && p.x <= Math.max(w.from.x, w.to.x) &&
    p.y >= Math.min(w.from.y, w.to.y) && p.y <= Math.max(w.from.y, w.to.y);
  const dots: Point[] = [];
  const terminals: Point[] = [];
  ends.forEach((p, i) => {
    if (ends.findIndex((q) => same(p, q)) !== i) return;
    const meets = ends.filter((q) => same(p, q)).length + 2 * wires.filter((w) => passes(w, p)).length;
    if (meets >= 3) dots.push(p);
    else if (meets === 1) terminals.push(p);
  });
  return { dots, terminals };
}

// -- logic --------------------------------------------------------------------
//
// The expression as gates, inputs on the left and the output on the right.
// Every input has a line of its own, so no two wires run over each other.

export interface PlacedGate {
  gate: string;
  /** The middle of its left side. */
  x: number;
  y: number;
  height: number;
}

export interface LogicDrawing {
  width: number;
  height: number;
  gates: PlacedGate[];
  wires: Point[][];
  inputs: (Point & { text: string })[];
  outputs: (Point & { text: string })[];
}

const LOGIC_ROW = 34;
const LOGIC_STEP = 94;
/** How far right of its left side each gate's output leaves it. */
const GATE_OUT: Record<string, number> = { NOT: 34, AND: 42, NAND: 50, OR: 44, NOR: 52, XOR: 50, XNOR: 58 };

/** How far right of its left side a wire meets the gate, `dy` from its middle:
 *  the back of an OR gate curves inwards. */
const contact = (gate: string, dy: number, height: number) =>
  /^(?:NOT|AND|NAND)$/.test(gate) ? 0 : 6 * (1 - ((2 * dy) / height) ** 2);

export function placeLogic(outputs: { name: string; tree: LogicNode }[]): LogicDrawing {
  const depth = (n: LogicNode): number => (typeof n === "string" ? 0 : 1 + Math.max(...n.inputs.map(depth)));
  const deepest = Math.max(1, ...outputs.map((o) => depth(o.tree)));
  const names = (n: LogicNode): string[] => (typeof n === "string" ? [n] : n.inputs.flatMap(names));
  const left = 18 + Math.max(...outputs.flatMap((o) => names(o.tree)).map((n) => textWidth(n, 14)));
  const drawing: LogicDrawing = { width: 0, height: 0, gates: [], wires: [], inputs: [], outputs: [] };
  let row = 0;

  /** Places a node and returns where its output is. */
  const put = (node: LogicNode, column: number): Point => {
    if (typeof node === "string") {
      const y = 22 + LOGIC_ROW * row++;
      drawing.inputs.push({ text: node, x: left - 8, y });
      return { x: left, y };
    }
    const ends = node.inputs.map((n) => put(n, column - 1));
    const x = left + 26 + (column - 1) * LOGIC_STEP;
    const y = (ends[0].y + ends[ends.length - 1].y) / 2;
    const spread = Math.min(16, 44 / Math.max(1, ends.length - 1));
    const pins = ends.map((_, i) => y + (i - (ends.length - 1) / 2) * spread);
    const height = node.gate === "NOT" ? 26 : Math.max(36, spread * (ends.length - 1) + 20);
    ends.forEach((end, i) => {
      const reached = { x: x + contact(node.gate, pins[i] - y, height), y: pins[i] };
      if (Math.abs(end.y - pins[i]) < 0.5) {
        drawing.wires.push([end, reached]);
        return;
      }
      // The outermost wire turns closest to the gate, so none cross.
      const turn = x - 8 - 6 * Math.min(i, ends.length - 1 - i);
      drawing.wires.push([end, { x: turn, y: end.y }, { x: turn, y: pins[i] }, reached]);
    });
    drawing.gates.push({ gate: node.gate, x, y, height });
    return { x: x + (GATE_OUT[node.gate] ?? 44), y };
  };

  const end = left + 26 + deepest * LOGIC_STEP - 16;
  for (const { name, tree } of outputs) {
    const out = put(tree, depth(tree) === 0 ? 1 : deepest);
    drawing.wires.push([out, { x: end, y: out.y }]);
    drawing.outputs.push({ text: name, x: end + 8, y: out.y });
  }
  drawing.width = end + 20 + Math.max(...outputs.map((o) => textWidth(o.name, 14)));
  drawing.height = 22 + LOGIC_ROW * (row - 1) + 24;
  return drawing;
}

// -- networks -----------------------------------------------------------------
//
// Nodes on a ring, so no line ever runs through a node it does not touch, in
// the order that crosses fewest lines, the start on the left. A tree is drawn
// as one: the root on top, and no arrows, because every branch leads down.

export interface PlacedEdge {
  edge: Edge;
  /** An SVG path, from rim to rim. */
  path: string;
  label: Point;
  /** Where the arrow head sits, and its angle in degrees. */
  tip: (Point & { angle: number }) | null;
}

export interface NetworkDrawing {
  width: number;
  height: number;
  radius: number;
  nodes: (Point & { text: string; start: boolean })[];
  edges: PlacedEdge[];
}

/** Whether one key comes before another in a search tree. */
function before(a: string, b: string): boolean {
  const [x, y] = [Number(a), Number(b)];
  return Number.isNaN(x) || Number.isNaN(y) ? a < b : x < y;
}

/** How far to the right of an only child its node stands: a half for a left
 *  child, minus a half for a right one. The branch says which, or the keys do in
 *  a search tree. Any other tree of twos fills from the left, as a heap does. */
function leanOf(below: Map<string, Edge[]>): (only: Edge) => number {
  const families = [...below.values()];
  const searched = families.every(
    (kids) => kids.length < 2 || (before(kids[0].b, kids[0].a) && before(kids[1].a, kids[1].b)),
  );
  const ofTwos = families.every((kids) => kids.length <= 2);
  return (only) => {
    const side = sideOf(only) || (searched && !before(only.b, only.a) ? "right" : "left");
    return !ofTwos ? 0 : side === "left" ? 0.5 : -0.5;
  };
}

function placeTree(root: string, below: Map<string, Edge[]>, radius: number): NetworkDrawing {
  const lean = leanOf(below);
  // In places as wide as a node. Every subtree keeps its width to itself.
  const place = (name: string, level: number): { width: number; at: number; spots: [string, Point][] } => {
    const kids = [...below.get(name)!].sort(
      (p, q) => Number(sideOf(p) === "right") - Number(sideOf(q) === "right"),
    );
    if (kids.length === 0) return { width: 1, at: 0.5, spots: [[name, { x: 0.5, y: level }]] };
    let width = 0;
    const heads: number[] = [];
    const spots: [string, Point][] = [];
    for (const kid of kids) {
      const part = place(kid.b, level + 1);
      heads.push(width + part.at);
      spots.push(...part.spots.map(([n, p]): [string, Point] => [n, { ...p, x: p.x + width }]));
      width += part.width;
    }
    let at = kids.length === 1 ? heads[0] + lean(kids[0]) : (heads[0] + heads[heads.length - 1]) / 2;
    const over = Math.max(0, 0.5 - at); // a node that stands out on the left
    for (const [, p] of spots) p.x += over;
    at += over;
    width = Math.max(width + over, at + 0.5);
    return { width, at, spots: [...spots, [name, { x: at, y: level }]] };
  };

  const { width, spots } = place(root, 0);
  const [across, down, pad] = [2 * radius + 12, 2 * radius + 26, 8];
  const spot = new Map(
    spots.map(([n, p]) => [n, { x: pad + p.x * across, y: pad + radius + p.y * down }]),
  );
  return {
    width: 2 * pad + width * across,
    height: 2 * (pad + radius) + down * Math.max(...spots.map(([, p]) => p.y)),
    radius,
    nodes: [...spot].map(([text, p]) => ({ text, ...p, start: false })),
    edges: [...below.values()].flat().map((edge) => {
      const [from, to] = [spot.get(edge.a)!, spot.get(edge.b)!];
      return {
        edge: sideOf(edge) ? { ...edge, label: "" } : edge,
        path: `M${xy(rimPoint(from, to, radius))} L${xy(rimPoint(to, from, radius))}`,
        label: { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 },
        tip: null,
      };
    }),
  };
}

export function placeNetwork(network: Network): NetworkDrawing {
  const names = networkNodes(network);
  const radius = 17 + Math.max(0, (Math.max(...names.map((n) => textWidth(n, 14))) - 24) / 2);
  const tree = readTree(network);
  if (tree) return placeTree(tree.root, tree.below, radius);
  const first = names.includes(network.start) ? network.start : names[0];
  const plain = network.edges.filter((e) => e.a !== e.b);
  const ring = [
    first,
    ...best(names.filter((n) => n !== first), (rest) => {
      const at = new Map([first, ...rest].map((n, i) => [n, i]));
      const spans = plain.map((e) => [at.get(e.a)!, at.get(e.b)!].sort((p, q) => p - q));
      // Short lines read best.
      const long = spans.reduce((s, [p, q]) => s + Math.min(q - p, names.length - q + p), 0);
      return crossings(spans) + 0.05 * long;
    }),
  ];

  const size = names.length;
  const rx = Math.max(92, 27 * size + (radius - 17) * 2);
  const ry = Math.max(78, 21 * size);
  const loops = network.edges.some((e) => e.a === e.b) ? 42 : 0;
  const pad = radius + 10 + loops;
  const centre = { x: rx + pad + (network.start ? 26 : 0), y: ry + pad };
  const spot = new Map(
    ring.map((n, i) => {
      const turn = Math.PI + (2 * Math.PI * i) / size;
      return [n, { x: centre.x + rx * Math.cos(turn), y: centre.y + ry * Math.sin(turn) }];
    }),
  );

  const placed: PlacedEdge[] = [];
  const labels: Point[] = [];
  for (const edge of network.edges) {
    const from = spot.get(edge.a)!;
    const to = spot.get(edge.b)!;
    if (edge.a === edge.b) {
      // A loop, on the side that faces away from the others, or above the
      // arrow that marks the start. Two labels on one state share its loop.
      const out =
        edge.a === network.start ? -1.95 : Math.atan2(from.y - centre.y, from.x - centre.x);
      const rim = (turn: number) => ({
        x: from.x + radius * Math.cos(out + turn),
        y: from.y + radius * Math.sin(out + turn),
      });
      const far = (turn: number) => ({
        x: from.x + (radius + 40) * Math.cos(out + turn),
        y: from.y + (radius + 40) * Math.sin(out + turn),
      });
      const [p, c1, c2, q] = [rim(-0.5), far(-0.55), far(0.55), rim(0.5)];
      const same = placed.filter((o) => o.edge.a === edge.a && o.edge.b === edge.b).length;
      placed.push({
        edge,
        path: `M${xy(p)} C${xy(c1)} ${xy(c2)} ${xy(q)}`,
        label: {
          x: from.x + (radius + 35) * Math.cos(out),
          y: from.y + (radius + 35) * Math.sin(out) + 15 * same,
        },
        tip: { ...q, angle: degrees(Math.atan2(q.y - c2.y, q.x - c2.x)) },
      });
      continue;
    }
    const twins = plain.filter((o) => (o.a === edge.a && o.b === edge.b) || (o.a === edge.b && o.b === edge.a));
    const mine = twins.indexOf(edge);
    // Lines between the same two nodes bow apart, by an amount that does not
    // depend on which way each one points.
    const side = edge.a < edge.b ? 1 : -1;
    const bow = twins.length > 1 ? side * (mine - (twins.length - 1) / 2) * (twins.length === 2 ? 44 : 34) : 0;
    const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
    const normal = { x: -(to.y - from.y) / length, y: (to.x - from.x) / length };
    const bend = {
      x: (from.x + to.x) / 2 + normal.x * bow * 2,
      y: (from.y + to.y) / 2 + normal.y * bow * 2,
    };
    const start = rimPoint(from, bend, radius);
    // An arrow's line stops short of its point, so the point stays sharp.
    const end = rimPoint(to, bend, radius + (edge.directed ? 8 : 0));
    const tip = rimPoint(to, bend, radius + 1.5);
    const along = (t: number): Point => ({
      x: (1 - t) ** 2 * start.x + 2 * t * (1 - t) * bend.x + t ** 2 * end.x,
      y: (1 - t) ** 2 * start.y + 2 * t * (1 - t) * bend.y + t ** 2 * end.y,
    });
    // The label sits where the other labels and lines are furthest away.
    const others = plain.filter((o) => o !== edge && !twins.includes(o));
    const clear = (p: Point) =>
      Math.min(
        1.6 * Math.min(99, ...labels.map((l) => Math.hypot(l.x - p.x, l.y - p.y))),
        ...others.map((o) => toSegment(p, spot.get(o.a)!, spot.get(o.b)!) * 2),
      );
    const label = [0.5, 0.42, 0.58, 0.34, 0.66, 0.27, 0.73]
      .map((t, i) => ({ p: along(t), score: Math.min(30, clear(along(t))) - i }))
      .reduce((a, b) => (b.score > a.score ? b : a)).p;
    if (edge.label) labels.push(label);
    placed.push({
      edge,
      path: bow === 0 ? `M${xy(start)} L${xy(end)}` : `M${xy(start)} Q${xy(bend)} ${xy(end)}`,
      label,
      tip: { ...tip, angle: degrees(Math.atan2(tip.y - bend.y, tip.x - bend.x)) },
    });
  }
  return {
    width: centre.x + rx + pad,
    height: 2 * centre.y,
    radius,
    nodes: ring.map((text) => ({ text, ...spot.get(text)!, start: text === network.start })),
    edges: placed,
  };
}

const xy = (p: Point) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`;
const degrees = (angle: number) => (angle * 180) / Math.PI;

function rimPoint(centre: Point, towards: Point, radius: number): Point {
  const d = Math.hypot(towards.x - centre.x, towards.y - centre.y) || 1;
  return {
    x: centre.x + ((towards.x - centre.x) * radius) / d,
    y: centre.y + ((towards.y - centre.y) * radius) / d,
  };
}

function toSegment(p: Point, a: Point, b: Point): number {
  const [dx, dy] = [b.x - a.x, b.y - a.y];
  const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
}

// -- plots --------------------------------------------------------------------

/** Round numbers that cover a range, about `count` of them. */
export function niceTicks(low: number, high: number, count = 6): number[] {
  const span = high - low || Math.abs(high) || 1;
  const raw = span / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw * 0.999) ?? 10 * power;
  const from = Math.floor(low / step + 1e-9);
  const to = Math.ceil(high / step - 1e-9);
  return Array.from({ length: to - from + 1 }, (_, i) => tidy((from + i) * step));
}

const tidy = (v: number) => parseFloat(v.toPrecision(12)) || 0;

/** The values marked on an axis. A graph made of a few straight lines is meant
 *  to be read exactly, so its corners are marked, the way a lecturer draws
 *  it; otherwise round numbers are. */
export function axisTicks(values: number[], exact: boolean, pixels: number, zero = false): number[] {
  // An axis starts at zero, unless its values are all far from it (years).
  const [least, most] = [Math.min(...values), Math.max(...values)];
  const far = !zero && (least > 0.4 * most || most < 0.4 * least) && least * most > 0;
  const low = far ? least : Math.min(0, least);
  const high = far ? most : Math.max(0, most);
  const round = niceTicks(low, high, Math.max(3, Math.min(8, Math.round(pixels / 62))));
  const corners = [...new Set([...(far ? [] : [0]), ...values].map(tidy))].sort((a, b) => a - b);
  if (!exact || corners.length > 9) return round;
  const room = (26 * (high - low || 1)) / pixels;
  const apart = corners.every((v, i) => i === 0 || v - corners[i - 1] >= room);
  return apart ? corners : round;
}

/** A smooth path through points that never overshoots them. */
export function smoothPath(points: Point[]): string {
  const n = points.length;
  if (n < 3 || points.some((p, i) => i > 0 && p.x <= points[i - 1].x)) {
    return points.map((p, i) => `${i === 0 ? "M" : "L"}${xy(p)}`).join(" ");
  }
  const slope = points.slice(1).map((p, i) => (p.y - points[i].y) / (p.x - points[i].x));
  const tangent = points.map((_, i) => {
    if (i === 0) return slope[0];
    if (i === n - 1) return slope[n - 2];
    if (slope[i - 1] * slope[i] <= 0) return 0;
    return (2 * slope[i - 1] * slope[i]) / (slope[i - 1] + slope[i]);
  });
  return points
    .map((p, i) => {
      if (i === 0) return `M${xy(p)}`;
      const before = points[i - 1];
      const third = (p.x - before.x) / 3;
      const c1 = { x: before.x + third, y: before.y + third * tangent[i - 1] };
      const c2 = { x: p.x - third, y: p.y - third * tangent[i] };
      return `C${xy(c1)} ${xy(c2)} ${xy(p)}`;
    })
    .join(" ");
}
