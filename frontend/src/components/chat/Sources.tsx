import clsx from "clsx";
import { ChevronDown } from "lucide-react";
import { useState } from "react";

import type { Source } from "../../api";
import { CHANNEL_LABEL, channelOf, type Channel } from "../../lib/nebula";

const DOT: Record<Channel, string> = {
  oiii: "bg-oiii",
  halpha: "bg-halpha",
  sii: "bg-sii",
  star: "bg-strong",
};

/** The evidence behind an answer, as catalogue entries: the file, which
 *  search found it (by its emission colour), whether the answer cites it.
 *  Collapsed to one line of names — evidence one click away, not competing
 *  with the answer for attention. */
export function Sources({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState(false);
  const cited = sources.filter((s) => s.cited);
  const shown = cited.length ? cited : sources;

  return (
    <section aria-label="Sources">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="group flex w-full flex-wrap items-center gap-x-2 gap-y-1.5 rounded-md py-1 text-left"
      >
        <span className="text-xs font-medium text-muted transition-colors group-hover:text-strong">
          {cited.length
            ? `Cites ${cited.length} of ${sources.length} passages`
            : `${sources.length} passage${sources.length === 1 ? "" : "s"} retrieved`}
        </span>
        {!open &&
          unique(shown.map((s) => fileName(s.source)))
            .slice(0, 4)
            .map((name) => (
              <span
                key={name}
                className="max-w-[22ch] truncate rounded-full bg-line/[0.07] px-2 py-0.5 text-2xs text-body"
              >
                {name}
              </span>
            ))}
        <ChevronDown
          className={clsx(
            "ml-auto h-3.5 w-3.5 text-muted transition-transform duration-200 ease-out",
            open && "rotate-180",
          )}
        />
      </button>

      {open && (
        <ol className="mt-2 flex flex-col gap-1 animate-slide-in-up">
          {sources.map((s) => {
            const channel = channelOf(s.retriever);
            return (
              <li
                key={s.chunk_id}
                className={clsx(
                  "rounded-lg px-3 py-2.5",
                  s.cited ? "bg-plate-2" : "bg-transparent",
                )}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={clsx("h-1.5 w-1.5 shrink-0 rounded-full", DOT[channel])}
                    title={`Found by: ${CHANNEL_LABEL[channel]}`}
                  />
                  <span className="min-w-0 truncate text-sm font-medium text-strong">
                    {fileName(s.source)}
                  </span>
                  {s.cited && <span className="shrink-0 text-2xs text-muted">cited</span>}
                  <span className="tabular ml-auto shrink-0 text-2xs text-muted" title="Relevance score">
                    {s.score.toFixed(2)}
                  </span>
                </div>
                <p className="mt-1 line-clamp-3 pl-3.5 text-sm leading-relaxed text-muted">
                  {s.snippet}
                </p>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

function unique(items: string[]): string[] {
  return [...new Set(items)];
}

export function fileName(path: string): string {
  const base = path.split(/[\\/]/).pop() ?? path;
  // Uploads are stored as "<8-hex id>_<original name>"; the id is noise here.
  return base.replace(/^[0-9a-f]{8}_/, "");
}
