import { placeNetwork } from "../../lib/drawing";
import { readTree, sideOf, type Network } from "../../lib/figures";
import { Drawing, Words } from "./Drawing";

export function NetworkFigure({ network }: { network: Network }) {
  const drawing = placeNetwork(network);
  const r = drawing.radius;
  return (
    <Drawing width={drawing.width} height={drawing.height} label={describe(network)}>
      {drawing.edges.map(({ edge, path, tip }, i) => (
        <g key={i}>
          <path d={path} />
          {edge.directed && tip && (
            <path
              d="M0,0 L-10.5,-4.6 L-10.5,4.6 Z"
              transform={`translate(${tip.x} ${tip.y}) rotate(${tip.angle})`}
              fill="currentColor"
              stroke="none"
            />
          )}
        </g>
      ))}
      {drawing.nodes.map((n) => (
        <g key={n.text}>
          {n.start && (
            <>
              <path d={`M${n.x - r - 24},${n.y} H${n.x - r - 9}`} />
              <path
                d={`M${n.x - r - 1.5},${n.y} l-10.5,-4.6 v9.2 Z`}
                fill="currentColor"
                stroke="none"
              />
            </>
          )}
          <circle cx={n.x} cy={n.y} r={r} />
          <Words x={n.x} y={n.y + 4.5} anchor="middle">
            {n.text}
          </Words>
        </g>
      ))}
      {drawing.edges.map(({ edge, label }, i) =>
        edge.label ? (
          <Words key={i} x={label.x} y={label.y + 4.5} anchor="middle" halo>
            {edge.label}
          </Words>
        ) : null,
      )}
    </Drawing>
  );
}

function describe(network: Network): string {
  const tree = readTree(network);
  if (tree) {
    const families = [...tree.below].filter(([, kids]) => kids.length > 0);
    const said = families.map(([node, kids]) => {
      // Of two, the first is the left one. An only child may be either.
      const only = kids.length === 1 && sideOf(kids[0]) ? ` on the ${sideOf(kids[0])}` : "";
      const names = kids.map((e) => [e.b, sideOf(e) ? "" : e.label].filter(Boolean).join(" "));
      return `${node} has ${names.join(" and ")} below it${only}`;
    });
    return [`Tree with ${tree.root} at the top.`, said.length ? `${said.join("; ")}.` : ""].join(" ").trim();
  }
  const edges = network.edges.map(
    (e) => `${e.a} ${e.directed ? "to" : "and"} ${e.b}${e.label ? `, ${e.label}` : ""}`,
  );
  const start = network.start ? ` It starts at ${network.start}.` : "";
  const alone = network.alone.length ? ` Without lines: ${network.alone.join(", ")}.` : "";
  return `Network of nodes and lines.${start} Lines: ${edges.join("; ")}.${alone}`;
}
