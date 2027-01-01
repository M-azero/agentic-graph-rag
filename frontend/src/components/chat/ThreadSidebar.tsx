import clsx from "clsx";
import { Plus, Trash2 } from "lucide-react";
import { useMemo, type ReactNode } from "react";

import type { ThreadInfo } from "../../api";
import { Skeleton } from "../ui";

/**
 * Group conversations the way someone looks for them: by when they last said
 * something, not alphabetically and not by creation date. A flat list of forty
 * titles is a list you scan; four short lists are ones you scan the right part
 * of.
 */
function group(threads: ThreadInfo[]): { label: string; items: ThreadInfo[] }[] {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfYesterday = startOfToday - 86_400_000;
  const startOfWeek = startOfToday - 6 * 86_400_000;

  const buckets: Record<string, ThreadInfo[]> = {
    Today: [],
    Yesterday: [],
    "Previous 7 days": [],
    Earlier: [],
  };

  for (const thread of threads) {
    const at = new Date(thread.updated_at || thread.created_at).getTime();
    if (Number.isNaN(at) || at >= startOfToday) buckets.Today.push(thread);
    else if (at >= startOfYesterday) buckets.Yesterday.push(thread);
    else if (at >= startOfWeek) buckets["Previous 7 days"].push(thread);
    else buckets.Earlier.push(thread);
  }

  return Object.entries(buckets)
    .filter(([, items]) => items.length > 0)
    .map(([label, items]) => ({ label, items }));
}

export function ThreadSidebar({
  threads,
  activeId,
  live,
  unseen,
  loading,
  header,
  onSelect,
  onCreate,
  onDelete,
  className,
}: {
  threads: ThreadInfo[];
  activeId: string | null;
  /** The conversations being answered right now: any number of them. */
  live: ReadonlySet<string>;
  /** The ones answered while another was open, and not read yet. */
  unseen: ReadonlySet<string>;
  loading: boolean;
  /** Rendered above the list. The shelf picker goes here: it scopes the whole
   *  list, since a conversation belongs to exactly one shelf. */
  header?: ReactNode;
  onSelect: (id: string) => void;
  onCreate: () => void;
  onDelete: (id: string) => void;
  className?: string;
}) {
  const groups = useMemo(() => group(threads), [threads]);

  return (
    <aside className={clsx("plate flex w-64 shrink-0 flex-col overflow-hidden", className)}>
      {header && <div className="border-b border-line/10 p-2">{header}</div>}

      <div className="p-2 pb-0">
        <button
          type="button"
          onClick={onCreate}
          className="flex h-9 w-full items-center gap-2 rounded-md px-2.5 text-sm font-medium text-strong transition-colors hover:bg-line/[0.07]"
        >
          <Plus className="h-4 w-4" />
          New conversation
        </button>
      </div>

      <nav aria-label="Conversations" className="min-h-0 flex-1 overflow-y-auto px-2 py-3">
        {loading ? (
          <div className="space-y-1.5 px-1">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-8 w-full" />
            ))}
          </div>
        ) : threads.length === 0 ? (
          <p className="px-2.5 py-4 text-sm text-muted">
            Conversations on this shelf show up here.
          </p>
        ) : (
          groups.map(({ label, items }) => (
            <section key={label} className="mb-4 last:mb-0">
              <h2 className="px-2.5 pb-1 text-xs text-muted">{label}</h2>
              <ul className="space-y-px">
                {items.map((thread) => {
                  const active = thread.id === activeId;
                  const answering = live.has(thread.id);
                  const answered = !answering && unseen.has(thread.id);
                  return (
                    <li key={thread.id} className="group relative">
                      <button
                        type="button"
                        onClick={() => onSelect(thread.id)}
                        aria-current={active ? "page" : undefined}
                        className={clsx(
                          "flex w-full items-center gap-2 rounded-md py-1.5 pl-2.5 pr-8 text-left text-sm transition-colors",
                          active
                            ? "bg-line/[0.09] font-medium text-strong"
                            : "text-body hover:bg-line/[0.05]",
                          answered && "font-medium text-strong",
                        )}
                        title={thread.title}
                      >
                        {(answering || answered) && (
                          <span
                            className={clsx(
                              "h-1.5 w-1.5 shrink-0 rounded-full bg-strong",
                              answering && "animate-twinkle",
                            )}
                            aria-hidden
                          />
                        )}
                        <span className="min-w-0 truncate">{thread.title}</span>
                        {(answering || answered) && (
                          // Said in words too: a dot alone does not tell which.
                          <span className="ml-auto shrink-0 text-xs font-normal text-muted group-focus-within:hidden group-hover:hidden">
                            {answering ? "answering" : "ready"}
                          </span>
                        )}
                      </button>
                      <button
                        type="button"
                        onClick={() => onDelete(thread.id)}
                        aria-label={`Delete ${thread.title}`}
                        // Hidden until hover or focus so the list stays calm,
                        // but always reachable by keyboard.
                        className="absolute right-1 top-1/2 -translate-y-1/2 rounded p-1.5 text-muted opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))
        )}
      </nav>
    </aside>
  );
}
