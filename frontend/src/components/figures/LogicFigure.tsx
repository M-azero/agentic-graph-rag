import { placeLogic, type PlacedGate } from "../../lib/drawing";
import { logicText, type Logic } from "../../lib/figures";
import { Drawing, Words } from "./Drawing";

export function LogicFigure({ logic }: { logic: Logic }) {
  const drawing = placeLogic(logic.outputs);
  const label = logic.outputs.map((o) => `${o.name} = ${logicText(o.tree)}`).join(". ");
  return (
    <Drawing width={drawing.width} height={drawing.height} label={`Logic circuit. ${label}.`}>
      {drawing.wires.map((points, i) => (
        <path key={i} d={points.map((p, k) => `${k === 0 ? "M" : "L"}${p.x},${p.y}`).join(" ")} />
      ))}
      {drawing.gates.map((gate, i) => (
        <Gate key={i} gate={gate} />
      ))}
      {drawing.inputs.map((input, i) => (
        <Words key={i} x={input.x} y={input.y + 4.5} anchor="end">
          {input.text}
        </Words>
      ))}
      {drawing.outputs.map((output, i) => (
        <Words key={i} x={output.x} y={output.y + 4.5}>
          {output.text}
        </Words>
      ))}
    </Drawing>
  );
}

/** The usual shapes: a flat back for AND, a curved one for OR, a second curve
 *  for XOR, and a small circle on the output of each inverted gate. */
function Gate({ gate: { gate, x, y, height } }: { gate: PlacedGate }) {
  const h = height / 2;
  const inverted = gate === "NOT" || gate === "NAND" || gate === "NOR" || gate === "XNOR";
  const exclusive = gate === "XOR" || gate === "XNOR";
  const o = exclusive ? 6 : 0;
  const [path, tip] =
    gate === "NOT"
      ? [`M0,${-h} L26,0 L0,${h} Z`, 26]
      : gate === "AND" || gate === "NAND"
        ? [`M0,${-h} H24 A18,${h} 0 0 1 24,${h} H0 Z`, 42]
        : [`M${o},${-h} Q${o + 26},${-h} ${o + 44},0 Q${o + 26},${h} ${o},${h} Q${o + 12},0 ${o},${-h} Z`, o + 44];
  return (
    <g transform={`translate(${x} ${y})`}>
      <path d={path} />
      {exclusive && <path d={`M0,${-h} Q12,0 0,${h}`} />}
      {inverted && <circle cx={tip + 4} r={4} fill="rgb(var(--plate))" />}
    </g>
  );
}
