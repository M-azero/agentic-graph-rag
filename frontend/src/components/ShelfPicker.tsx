import { Check, ChevronsUpDown, Plus, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { PresetOption, ShelfInfo } from "../api";
import { Alert, Button, Input, Select } from "./ui";

/** The active shelf, and a menu to switch, add or remove one.
 *
 *  A shelf is a subject — a maths textbook and a programming manual are two
 *  knowledge bases, not one — so this control decides which documents a
 *  question can reach. It sits at the top of the conversation list because it
 *  scopes the whole conversation: a thread is pinned to its shelf when it is
 *  created.
 *
 *  A new shelf is named inline, in the menu itself: two fields do not need a
 *  dialog over the whole app.
 */
export function ShelfPicker({
  shelves,
  activeId,
  presets,
  maxShelves,
  disabled,
  onSelect,
  onCreate,
  onDelete,
}: {
  shelves: ShelfInfo[];
  activeId: string | null;
  presets: PresetOption[];
  maxShelves: number;
  disabled?: boolean;
  onSelect: (id: string | null) => void;
  onCreate: (name: string, preset: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [preset, setPreset] = useState("general");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  const active = shelves.find((s) => (s.id ?? null) === activeId) ?? shelves[0];
  const full = shelves.length >= maxShelves;

  // Close on an outside press or Escape. Without both, the menu stays open
  // behind whatever the user clicked next.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function close() {
    setOpen(false);
    setAdding(false);
    setError("");
  }

  async function submit() {
    const trimmed = name.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError("");
    try {
      await onCreate(trimmed, preset);
      setName("");
      setPreset("general");
      close();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the shelf.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(shelf: ShelfInfo) {
    if (!shelf.id) return;
    // A native confirm: this destroys a knowledge graph that took an ingest to
    // build, and the count makes the cost concrete.
    const ok = window.confirm(
      `Delete "${shelf.name}" and its ${shelf.files} document${
        shelf.files === 1 ? "" : "s"
      }? This can't be undone.`,
    );
    if (!ok) return;
    await onDelete(shelf.id);
  }

  const presetOf = (id: string) => presets.find((p) => p.id === id);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => (open ? close() : setOpen(true))}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left transition-colors hover:bg-line/[0.06] disabled:pointer-events-none disabled:opacity-50"
      >
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold text-strong [font-stretch:110%]">
            {active?.name ?? "My documents"}
          </span>
          <span className="tabular block text-xs text-muted">
            {active?.files ?? 0} document{active?.files === 1 ? "" : "s"}
            {active && presetOf(active.preset) && active.preset !== "general"
              ? `, ${presetOf(active.preset)!.label}`
              : ""}
          </span>
        </span>
        <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-muted" />
      </button>

      {open && (
        <div className="absolute left-0 right-0 top-full z-30 mt-1 origin-top overflow-hidden rounded-lg border border-line/15 bg-plate shadow-lift animate-slide-in-up">
          {!adding ? (
            <>
              <ul role="listbox" aria-label="Shelves" className="max-h-64 overflow-y-auto p-1">
                {shelves.map((shelf) => {
                  const id = shelf.id ?? null;
                  const selected = id === (active?.id ?? null);
                  return (
                    <li key={shelf.id ?? "default"} className="group flex items-center">
                      <button
                        type="button"
                        role="option"
                        aria-selected={selected}
                        onClick={() => {
                          onSelect(id);
                          close();
                        }}
                        className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-line/[0.06]"
                      >
                        <span className="w-3.5 shrink-0">
                          {selected && <Check className="h-3.5 w-3.5 text-strong" />}
                        </span>
                        <span className="min-w-0 flex-1 truncate text-sm text-body">
                          {shelf.name}
                        </span>
                        <span className="tabular shrink-0 text-xs text-muted">{shelf.files}</span>
                      </button>
                      {/* The default shelf has no delete: its corpus is where
                          everything uploaded before shelves existed lives. */}
                      {!shelf.is_default && (
                        <button
                          type="button"
                          onClick={() => void remove(shelf)}
                          aria-label={`Delete ${shelf.name}`}
                          className="mx-1 rounded p-1 text-muted opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 group-hover:opacity-100"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
              <div className="border-t border-line/10 p-1">
                <button
                  type="button"
                  onClick={() => setAdding(true)}
                  disabled={full}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm text-body hover:bg-line/[0.06] disabled:pointer-events-none disabled:text-muted"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {full ? `All ${maxShelves} shelves in use` : "New shelf"}
                </button>
              </div>
            </>
          ) : (
            <form
              className="space-y-3 p-3 animate-develop"
              onSubmit={(e) => {
                e.preventDefault();
                void submit();
              }}
            >
              <div>
                <label htmlFor="shelf-name" className="mb-1 block text-sm font-medium text-body">
                  Name
                </label>
                <Input
                  id="shelf-name"
                  autoFocus
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Maths textbook"
                  maxLength={80}
                  className="h-9"
                />
              </div>
              <div>
                <label htmlFor="shelf-mode" className="mb-1 block text-sm font-medium text-body">
                  Default mode
                </label>
                <Select
                  id="shelf-mode"
                  value={preset}
                  onChange={(e) => setPreset(e.target.value)}
                  className="h-9"
                >
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </Select>
              </div>
              <p className="text-xs text-muted">
                A shelf's documents are searched together and kept apart from every
                other shelf.
              </p>
              {error && <Alert>{error}</Alert>}
              <div className="flex justify-end gap-1.5">
                <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>
                  Back
                </Button>
                <Button size="sm" variant="primary" type="submit" loading={busy} disabled={!name.trim()}>
                  Create shelf
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
