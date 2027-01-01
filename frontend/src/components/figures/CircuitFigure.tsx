import { LABEL_GAP, partLabel, placeCircuit, type PlacedPart } from "../../lib/drawing";
import type { Circuit } from "../../lib/figures";
import { Drawing, PartName, Words } from "./Drawing";

/** A part's symbol, lying on its side with its first end on the left. `reach`
 *  is half its length, `half` half its height. */
interface Symbol {
  reach: number;
  half: number;
  path: string;
}

const circle = (r: number) => `M${-r},0 a${r},${r} 0 1 0 ${2 * r},0 a${r},${r} 0 1 0 ${-2 * r},0`;
const box = (w: number, h: number) => `M${-w},${-h} H${w} V${h} H${-w} Z`;
const DIAMOND = "M-19,0 L0,-17 L19,0 L0,17 Z";
const ARROW = "M-8,0 H8.5 M3.5,-4.5 L8.5,0 L3.5,4.5";
const DIODE = "M-9,-9 L9,0 L-9,9 Z M9,-9 V9";

const SYMBOLS: Record<string, Symbol> = {
  resistor: { reach: 23, half: 7, path: "M-23,0 L-19.2,-7 L-11.5,7 L-3.8,-7 L3.8,7 L11.5,-7 L19.2,7 L23,0" },
  impedance: { reach: 22, half: 8, path: box(22, 8) },
  capacitor: { reach: 4, half: 13, path: "M-4,-13 V13 M4,-13 V13" },
  inductor: {
    reach: 24,
    half: 8,
    path: "M-24,0 a6,7.5 0 0 1 12,0 a6,7.5 0 0 1 12,0 a6,7.5 0 0 1 12,0 a6,7.5 0 0 1 12,0",
  },
  // The long plate is the positive side.
  battery: { reach: 10.5, half: 13, path: "M-10.5,-13 V13 M-3.5,-6 V6 M3.5,-13 V13 M10.5,-6 V6" },
  "voltage source": { reach: 17, half: 17, path: circle(17) },
  "current source": { reach: 17, half: 17, path: `${circle(17)} ${ARROW}` },
  "dependent voltage source": { reach: 19, half: 17, path: DIAMOND },
  "dependent current source": { reach: 19, half: 17, path: `${DIAMOND} ${ARROW}` },
  diode: { reach: 9, half: 9, path: DIODE },
  led: { reach: 9, half: 19, path: `${DIODE} M1,-11 l6,-7 M7,-18 l-4.5,1 M7,-18 l-0.5,4.5 M9,-10 l6,-7 M15,-17 l-4.5,1 M15,-17 l-0.5,4.5` },
  lamp: { reach: 14, half: 14, path: `${circle(14)} M-9.9,-9.9 L9.9,9.9 M-9.9,9.9 L9.9,-9.9` },
  voltmeter: { reach: 15, half: 15, path: circle(15) },
  ammeter: { reach: 15, half: 15, path: circle(15) },
  fuse: { reach: 19, half: 7, path: `${box(19, 7)} M-19,0 H19` },
  wire: { reach: 0, half: 0, path: "" },
  box: { reach: 24, half: 13, path: box(24, 13) },
};

const OPEN: Symbol = { reach: 16, half: 13, path: "M-11,-1.5 L11.5,-12" };
const CLOSED: Symbol = { reach: 16, half: 7, path: "M-10.5,0 H10.5" };

/** Kinds whose names are words or symbols already, not a letter and a number. */
const PLAIN = /^(?:led|lamp|voltmeter|ammeter|box|dependent)|^$/;

export function CircuitFigure({ circuit }: { circuit: Circuit }) {
  const drawing = placeCircuit(circuit);
  const { ground } = drawing;
  return (
    <Drawing width={drawing.width} height={drawing.height} label={describe(circuit)}>
      {drawing.wires.map(([p, q], i) => (
        <path key={i} d={`M${p.x},${p.y} L${q.x},${q.y}`} />
      ))}
      {drawing.parts.map((placed) => (
        <PartDrawing key={placed.part.name} placed={placed} ac={circuit.ac} />
      ))}
      {ground && (
        <path
          d={`M${ground.x},${ground.y} v10 m-10,0 h20 m-16.5,4.5 h13 m-9.5,4.5 h6`}
        />
      )}
      {drawing.dots.map((p) => (
        <circle key={`${p.x},${p.y}`} cx={p.x} cy={p.y} r={2.8} fill="currentColor" stroke="none" />
      ))}
      {drawing.terminals.map((p) => (
        <circle key={`${p.x},${p.y}`} cx={p.x} cy={p.y} r={3.2} fill="rgb(var(--plate))" />
      ))}
      {drawing.names.map((n) => (
        <Words key={n.text} x={n.x} y={n.y} anchor="end" quiet>
          {n.text}
        </Words>
      ))}
    </Drawing>
  );
}

function PartDrawing({ placed, ac }: { placed: PlacedPart; ac: boolean }) {
  const { part, from, to, vertical } = placed;
  const symbol =
    part.kind === "switch"
      ? /^\s*(?:closed|opens)\b/i.test(part.value) ? CLOSED : OPEN
      : SYMBOLS[part.kind] ?? SYMBOLS.box;
  const middle = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 };
  const half = Math.hypot(to.x - from.x, to.y - from.y) / 2;
  const turn = (Math.atan2(to.y - from.y, to.x - from.x) * 180) / Math.PI;
  const source = part.kind === "voltage source";
  const sine = source && ac;
  return (
    <g>
      <g transform={`translate(${middle.x} ${middle.y}) rotate(${turn})`}>
        <path d={`M${-half},0 H${-symbol.reach} M${symbol.reach},0 H${half} ${symbol.path}`} />
        {part.kind === "switch" && (
          <>
            <circle cx={-13.3} r={2.7} fill="rgb(var(--plate))" />
            <circle cx={13.3} r={2.7} fill="rgb(var(--plate))" />
          </>
        )}
        {((source && !ac) || part.kind === "dependent voltage source") && (
          // The minus stays level whichever way the part is turned.
          <path d={`M-11.5,0 h6 M-8.5,-3 v6 ${vertical ? "M8.5,-3 v6" : "M5.5,0 h6"}`} />
        )}
      </g>
      {sine && <path d={`M${middle.x - 9},${middle.y} q4.5,-9 9,0 t9,0`} />}
      {(sine || part.kind === "battery") && <Polarity placed={placed} reach={symbol.reach} />}
      {(part.kind === "voltmeter" || part.kind === "ammeter") && (
        <Words x={middle.x} y={middle.y + 4.5} anchor="middle">
          {part.kind === "voltmeter" ? "V" : "A"}
        </Words>
      )}
      <PartLabel placed={placed} middle={middle} half={symbol.half} />
    </g>
  );
}

/** A plus beside the positive end, for symbols with no room for it inside. */
function Polarity({ placed, reach }: { placed: PlacedPart; reach: number }) {
  const { from, to, vertical } = placed;
  const ahead = vertical ? Math.sign(from.y - to.y) : Math.sign(from.x - to.x);
  const along = ahead * (reach + 9);
  const x = (from.x + to.x) / 2 + (vertical ? -11 : along);
  const y = (from.y + to.y) / 2 + (vertical ? along : 12);
  return <path d={`M${x - 3},${y} h6 M${x},${y - 3} v6`} />;
}

function PartLabel({
  placed,
  middle,
  half,
}: {
  placed: PlacedPart;
  middle: { x: number; y: number };
  half: number;
}) {
  const { part, vertical } = placed;
  let { name, value } = partLabel(part);
  const unknown = value === "?";
  if (unknown) value = "";
  if (!name && !value) return null;
  const title = (
    <>
      <PartName name={name} plain={PLAIN.test(part.kind) || /^(?:SW|LOAD|LDR)/i.test(name)} />
      {unknown && " = ?"}
    </>
  );
  // Beside an upright part, above one that lies along the top.
  const x = vertical ? middle.x + LABEL_GAP : middle.x;
  const last = vertical ? middle.y + (value ? 13 : 4.5) : middle.y - half - 8;
  return (
    <>
      <Words x={x} y={value ? last - 16 : last} anchor={vertical ? "start" : "middle"}>
        {title}
      </Words>
      {value && (
        <Words x={x} y={last} anchor={vertical ? "start" : "middle"}>
          {value}
        </Words>
      )}
    </>
  );
}

/** "Circuit. Voltage source V1, 12 V, from a to ground…" */
function describe(circuit: Circuit): string {
  const node = (n: string) => (n === "0" ? "ground" : `node ${n}`);
  const parts = circuit.parts.map((p) => {
    const ends = /source|battery/.test(p.kind)
      ? p.kind.includes("current")
        ? `driving current from ${node(p.a)} to ${node(p.b)}`
        : `positive side at ${node(p.a)}, other side at ${node(p.b)}`
      : `between ${node(p.a)} and ${node(p.b)}`;
    const value = p.value === "?" ? "value unknown" : p.value;
    return `${p.kind === "box" ? "part" : p.kind} ${p.name}${value ? `, ${value}` : ""}, ${ends}`;
  });
  return `Circuit diagram. ${parts.map((p) => p[0].toUpperCase() + p.slice(1)).join(". ")}.`;
}
