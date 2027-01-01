import { Component, memo, type ReactNode } from "react";

import { readCircuit, readLogic, readNetwork, readPlot, type FigureName } from "../../lib/figures";
import { CircuitFigure } from "./CircuitFigure";
import { LogicFigure } from "./LogicFigure";
import { NetworkFigure } from "./NetworkFigure";
import { PlotFigure } from "./PlotFigure";

/** An exam question's figure, drawn from the lines that describe it. Lines
 *  that cannot all be read are shown as they are: a drawing with a part
 *  missing would be a different question. */
export const Figure = memo(function Figure(figure: FigureProps) {
  return (
    <Guarded key={figure.text} lines={<Lines {...figure} />}>
      <Drawn {...figure} />
    </Guarded>
  );
});

interface FigureProps {
  kind: FigureName;
  text: string;
}

function Lines({ text }: FigureProps) {
  return (
    <pre>
      <code>{text}</code>
    </pre>
  );
}

function Drawn(figure: FigureProps) {
  return draw(figure) ?? <Lines {...figure} />;
}

/** A model wrote the lines, and they can hold anything. A drawing that fails
 *  on them must not take the whole conversation with it. */
class Guarded extends Component<{ lines: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.lines : this.props.children;
  }
}

function draw({ kind, text }: FigureProps) {
  if (kind === "circuit") {
    const circuit = readCircuit(text);
    return circuit.problems.length > 0 ? null : <CircuitFigure circuit={circuit} />;
  }
  if (kind === "logic") {
    const logic = readLogic(text);
    return logic.problems.length > 0 ? null : <LogicFigure logic={logic} />;
  }
  if (kind === "plot") {
    const plot = readPlot(text);
    return plot.problems.length > 0 ? null : <PlotFigure plot={plot} />;
  }
  const network = readNetwork(text);
  return network.problems.length > 0 ? null : <NetworkFigure network={network} />;
}
