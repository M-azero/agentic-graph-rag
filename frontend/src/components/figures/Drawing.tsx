import type { ReactNode } from "react";

/** The frame every figure is drawn in: ink on the plate, one line weight. A
 *  wide drawing shrinks a little to fit, and after that scrolls sideways, so
 *  its labels stay readable on a phone. */
export function Drawing({
  width,
  height,
  label,
  children,
}: {
  width: number;
  height: number;
  /** What the drawing shows, for whoever cannot see it. */
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="figure overflow-x-auto">
      <svg
        viewBox={`0 0 ${Math.ceil(width)} ${Math.ceil(height)}`}
        role="img"
        aria-label={label}
        className="mx-auto block h-auto text-strong"
        style={{ width: "100%", maxWidth: width, minWidth: Math.min(width, Math.max(260, width * 0.78)) }}
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
        fontSize={13}
      >
        {children}
      </svg>
    </div>
  );
}

/** Words on a drawing. */
export function Words({
  x,
  y,
  anchor = "start",
  quiet,
  halo,
  children,
}: {
  x: number;
  y: number;
  anchor?: "start" | "middle" | "end";
  quiet?: boolean;
  /** Clears the lines behind it. */
  halo?: boolean;
  children: ReactNode;
}) {
  return (
    <text
      x={x}
      y={y}
      textAnchor={anchor}
      fill="currentColor"
      className={quiet ? "text-muted" : undefined}
      stroke={halo ? "rgb(var(--plate))" : "none"}
      strokeWidth={halo ? 6 : 0}
      paintOrder="stroke"
    >
      {children}
    </text>
  );
}

// "Rload", "V1": a quantity's letter, and what tells it apart.
const QUANTITY = /^([RCLVIEZDFS])(\d{1,3}|[a-zA-Z][A-Za-z0-9]{0,3})$/;

/** A part's name the way it is printed: R1 with its 1 below the line. */
export function PartName({ name, plain }: { name: string; plain?: boolean }) {
  const match = plain ? null : QUANTITY.exec(name);
  if (!match) return <>{name}</>;
  return (
    <>
      {match[1]}
      <tspan dy={3.5} fontSize="0.76em">
        {match[2]}
      </tspan>
      {/* Back up to the line, for what follows. */}
      <tspan dy={-3.5}>{"\u200b"}</tspan>
    </>
  );
}
