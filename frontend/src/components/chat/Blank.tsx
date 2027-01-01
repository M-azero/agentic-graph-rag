import { createContext, useContext } from "react";

/** What has been written in the empty cells of a question's tables. */
export const Blanks = createContext<{
  values: Record<number, string>;
  write: (index: number, value: string) => void;
} | null>(null);

/** An empty cell of a table, as a place to write its value. */
export function Blank({ index }: { index: number }) {
  const blanks = useContext(Blanks);
  if (!blanks) return null;
  return (
    <input
      value={blanks.values[index] ?? ""}
      onChange={(e) => blanks.write(index, e.target.value)}
      aria-label={`Empty cell ${index + 1}`}
      autoComplete="off"
      className="-my-1 h-8 w-full min-w-[4.5rem] max-w-[9rem] rounded-sm border border-line/25 bg-plate px-2 text-sm text-strong transition-colors hover:border-line/40 focus:border-star/60 focus:outline-none"
    />
  );
}
