import clsx from "clsx";
import { ArrowUp, Square } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import type { ModelOption, PresetOption } from "../../api";
import { matching, parseCommand, type SlashCommand } from "../../lib/commands";

const MAX_HEIGHT = 220;

const PICK =
  "h-7 cursor-pointer appearance-none rounded-full bg-line/[0.07] pl-2.5 pr-6 text-xs text-body " +
  "bg-no-repeat transition-colors hover:bg-line/[0.12] hover:text-strong focus:outline-none " +
  "focus-visible:outline-2 disabled:opacity-50";

const CHEVRON = {
  backgroundImage:
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='8' height='5' viewBox='0 0 8 5'%3E%3Cpath d='M1 1l3 3 3-3' fill='none' stroke='%23889aa1' stroke-width='1.3'/%3E%3C/svg%3E\")",
  backgroundPosition: "right 0.55rem center",
};

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  busy,
  waiting,
  preset,
  onPresetChange,
  presets,
  model,
  onModelChange,
  models,
  shelfName,
  disabled,
}: {
  value: string;
  onChange: (v: string) => void;
  /** Sends what is in the box, or `text` when given (a command picked from
   *  the "/" menu that needs nothing after it). */
  onSend: (text?: string) => void;
  onStop: () => void;
  busy: boolean;
  /** The chat is not ready to be asked yet: still loading, or being created. */
  waiting?: boolean;
  // The job the assistant is doing — study, finance, legal… The list comes
  // from the server (`/auth/me`), so this component never hardcodes it.
  preset: string;
  onPresetChange: (v: string) => void;
  presets: PresetOption[];
  model: string;
  onModelChange: (v: string) => void;
  models: ModelOption[];
  shelfName: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  // The "/" menu: open while a command name is being typed.
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const options = matching(value);
  const menuOpen = !!options && options.length > 0 && dismissed !== value && !disabled;
  const typed = menuOpen ? null : parseCommand(value);

  useEffect(() => setActive(0), [value]);

  function pick(command: SlashCommand) {
    if (command.hint) {
      onChange(`/${command.name} `);
      ref.current?.focus();
    } else {
      onSend(`/${command.name}`);
    }
  }

  // Grow with the text, up to a point, then scroll — a fixed single line hides
  // what you typed, and unbounded growth eats the conversation.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, [value]);

  // Back to the input when an answer finishes, so the next question is one
  // keystroke away. Not away from where somebody is typing: an exam paper can
  // be worked on while the rest of it is being written.
  useEffect(() => {
    const at = document.activeElement;
    if (!busy && (!at || at === document.body)) ref.current?.focus({ preventScroll: true });
  }, [busy]);

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (menuOpen && options) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const step = event.key === "ArrowDown" ? 1 : -1;
        setActive((i) => (i + step + options.length) % options.length);
        return;
      }
      if ((event.key === "Enter" || event.key === "Tab") && !event.nativeEvent.isComposing) {
        event.preventDefault();
        pick(options[Math.min(active, options.length - 1)]);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setDismissed(value);
        return;
      }
    }
    // Enter sends, Shift+Enter breaks the line. Not while composing (IME).
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!busy && !waiting && value.trim()) onSend();
    }
  }

  const description = presets.find((p) => p.id === preset)?.description;

  return (
    <div className="plate relative p-1.5 transition-[border-color] duration-200 focus-within:border-line/30">
      {menuOpen && options && (
        <ul
          id="composer-commands"
          role="listbox"
          aria-label="Commands"
          className="plate absolute inset-x-0 bottom-full z-20 mb-2 max-h-72 overflow-y-auto p-1 shadow-lift"
        >
          {options.map((c, i) => (
            <li
              key={c.name}
              id={`composer-command-${c.name}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => {
                e.preventDefault(); // keep the focus in the box
                pick(c);
              }}
              onMouseEnter={() => setActive(i)}
              className={clsx(
                "flex cursor-pointer items-baseline gap-3 rounded-md px-3 py-2",
                i === active ? "bg-line/[0.08]" : "",
              )}
            >
              <span className="w-24 shrink-0 font-mono text-sm text-strong">/{c.name}</span>
              <span className="min-w-0 truncate text-sm text-body">{c.about}</span>
              {c.kind === "action" && (
                <span className="ml-auto shrink-0 text-xs text-muted">here</span>
              )}
            </li>
          ))}
        </ul>
      )}
      <label htmlFor="composer" className="sr-only">
        Ask {shelfName}
      </label>
      <textarea
        id="composer"
        ref={ref}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        rows={1}
        disabled={disabled}
        placeholder={`Ask ${shelfName} a question, or type / for commands`}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? "composer-commands" : undefined}
        aria-activedescendant={
          menuOpen && options?.[active] ? `composer-command-${options[active].name}` : undefined
        }
        className="block w-full resize-none bg-transparent px-3 pb-2 pt-2.5 text-base text-strong focus:outline-none disabled:opacity-60"
      />
      {typed && (
        <p className="px-3 pb-1 text-xs text-muted">
          <span className="font-mono text-body">/{typed.command.name}</span> · {typed.command.about}
          {typed.command.hint && !typed.rest && <> · type {typed.command.hint}</>}
        </p>
      )}

      <div className="flex items-center gap-1.5 px-1.5 pb-1">
        <select
          value={preset}
          onChange={(e) => onPresetChange(e.target.value)}
          aria-label="Mode"
          title={description}
          className={PICK}
          style={CHEVRON}
        >
          {presets.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>

        {models.length > 1 && (
          <select
            value={model}
            onChange={(e) => onModelChange(e.target.value)}
            aria-label="Model"
            className={PICK}
            style={CHEVRON}
          >
            {models.map((m) => (
              <option key={m.model} value={m.model}>
                {m.label}
              </option>
            ))}
          </select>
        )}

        <div className="ml-auto">
          {busy ? (
            <button
              type="button"
              onClick={onStop}
              className="flex h-8 items-center gap-1.5 rounded-full border border-line/20 px-3 text-sm text-strong transition-colors hover:border-line/40"
            >
              <Square className="h-2.5 w-2.5 fill-current" />
              Stop
            </button>
          ) : (
            <button
              type="button"
              onClick={() => onSend()}
              disabled={!value.trim() || disabled || waiting}
              aria-label="Send"
              className="flex h-8 w-8 items-center justify-center rounded-full bg-star text-star-ink transition-[opacity,transform] duration-150 ease-out active:scale-[0.96] disabled:opacity-25"
            >
              <ArrowUp className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
