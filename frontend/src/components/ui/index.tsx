// The shared primitives. Every surface of the app is built from these, so the
// app reads as one instrument rather than a set of screens.

import clsx from "clsx";
import {
  forwardRef,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md" | "lg";

// Primary is the brightest object in the frame: starlight on the dark
// exposure, ink on the plate. Everything else stays in the plate's own tones.
const VARIANTS: Record<Variant, string> = {
  primary:
    "bg-star text-star-ink hover:bg-star/90 active:translate-y-px",
  secondary:
    "border border-line/15 bg-plate-2 text-strong hover:border-line/30 active:translate-y-px",
  ghost: "text-muted hover:bg-line/[0.07] hover:text-strong",
  danger: "border border-danger/40 text-danger hover:bg-danger/10",
};

const SIZES: Record<Size, string> = {
  sm: "h-8 px-2.5 text-sm gap-1.5",
  md: "h-9 px-3.5 text-sm gap-2",
  lg: "h-11 px-5 text-base gap-2",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  loading?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading, className, children, disabled, type, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      disabled={disabled || loading}
      className={clsx(
        "inline-flex select-none items-center justify-center whitespace-nowrap rounded-md font-medium",
        "transition-[background-color,border-color,color,transform] duration-200 ease-out",
        "disabled:pointer-events-none disabled:opacity-45",
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...rest}
    >
      {loading && <Spinner className="h-3.5 w-3.5" />}
      {children}
    </button>
  );
});

/** A small orbit: one bright point travelling a faint ring. */
export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={clsx(
        "inline-block animate-[spin_0.9s_linear_infinite] rounded-full border-[1.5px] border-current border-t-transparent opacity-80",
        className ?? "h-4 w-4",
      )}
    />
  );
}

const FIELD =
  "w-full rounded-md border border-line/15 bg-plate px-3 text-sm text-strong " +
  "transition-colors hover:border-line/25 focus:border-star/60 focus:outline-none " +
  "disabled:opacity-60";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className, ...rest }, ref) {
    return <input ref={ref} className={clsx(FIELD, "h-10", className)} {...rest} />;
  },
);

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  TextareaHTMLAttributes<HTMLTextAreaElement>
>(function Textarea({ className, ...rest }, ref) {
  return <textarea ref={ref} className={clsx(FIELD, "py-2", className)} {...rest} />;
});

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  function Select({ className, ...rest }, ref) {
    return (
      <select
        ref={ref}
        className={clsx(FIELD, "h-10 cursor-pointer appearance-none bg-no-repeat pr-8", className)}
        style={{
          backgroundImage:
            "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23889aa1' stroke-width='1.4'/%3E%3C/svg%3E\")",
          backgroundPosition: "right 0.7rem center",
        }}
        {...rest}
      />
    );
  },
);

export function Label({ children, htmlFor }: { children: ReactNode; htmlFor?: string }) {
  return (
    <label htmlFor={htmlFor} className="mb-1.5 block text-sm font-medium text-body">
      {children}
    </label>
  );
}

export function Field({
  label,
  hint,
  error,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {error ? (
        <p className="mt-1.5 text-sm text-danger">{error}</p>
      ) : hint ? (
        <p className="mt-1.5 text-sm text-muted">{hint}</p>
      ) : null}
    </div>
  );
}

/** A plate: a working surface over the gas. */
export function Panel({
  children,
  className,
  padded = true,
  as: Tag = "section",
}: {
  children: ReactNode;
  className?: string;
  padded?: boolean;
  as?: "section" | "div" | "aside";
}) {
  return <Tag className={clsx("plate", padded && "p-5", className)}>{children}</Tag>;
}

export function PanelTitle({
  children,
  action,
  hint,
}: {
  children: ReactNode;
  action?: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="mb-4 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 className="text-base font-semibold text-strong [font-stretch:110%]">{children}</h2>
        {hint && <p className="mt-0.5 text-sm text-muted">{hint}</p>}
      </div>
      {action}
    </div>
  );
}

type Tone = "neutral" | "positive" | "caution" | "danger" | "oiii" | "halpha" | "sii";

const TONES: Record<Tone, string> = {
  neutral: "bg-line/[0.08] text-muted",
  positive: "bg-positive/[0.12] text-positive",
  caution: "bg-caution/[0.12] text-caution",
  danger: "bg-danger/[0.12] text-danger",
  oiii: "bg-oiii/[0.12] text-oiii",
  halpha: "bg-halpha/[0.12] text-halpha",
  sii: "bg-sii/[0.12] text-sii",
};

export function Tag({ children, tone = "neutral" }: { children: ReactNode; tone?: Tone }) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-2xs font-medium",
        TONES[tone],
      )}
    >
      {children}
    </span>
  );
}

export function EmptyState({
  title,
  description,
  action,
  mark = true,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  mark?: boolean;
}) {
  return (
    <div className="flex flex-col items-start px-1 py-10">
      {mark && <StarMark className="mb-5 h-9 w-9 text-strong/80" />}
      <p className="display text-xl">{title}</p>
      {description && <p className="mt-2 max-w-[52ch] text-sm text-muted">{description}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

/** A loading placeholder shaped like the content it stands in for. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div className={clsx("relative overflow-hidden rounded-md bg-line/[0.07]", className)}>
      <div className="absolute inset-0 animate-scan bg-[linear-gradient(90deg,transparent,rgb(var(--line)/0.08),transparent)]" />
    </div>
  );
}

export function Alert({
  tone = "danger",
  children,
}: {
  tone?: "danger" | "caution" | "positive";
  children: ReactNode;
}) {
  const tones = {
    danger: "border-danger/30 bg-danger/[0.08] text-danger",
    caution: "border-caution/30 bg-caution/[0.08] text-caution",
    positive: "border-positive/30 bg-positive/[0.08] text-positive",
  };
  return (
    <div role="alert" className={clsx("rounded-md border px-3 py-2.5 text-sm", tones[tone])}>
      {children}
    </div>
  );
}

/** Usage against a limit: one row of a meter list — name, bar, figure.
 *
 *  The fill carries severity (starlight, then caution near the ceiling, then
 *  danger at it) and the track is a faint step of the same ink, so the state
 *  reads across the whole bar. Severity never rides on colour alone: near and
 *  at the limit the row says so in words. */
export function Meter({
  label,
  used,
  max,
  unit = "",
  hint,
}: {
  label: string;
  used: number;
  max: number;
  unit?: string;
  hint?: string;
}) {
  const pct = max > 0 ? Math.min(100, (used / max) * 100) : 0;
  const level = pct >= 100 ? "at" : pct >= 80 ? "near" : "ok";
  const fill = level === "at" ? "bg-danger" : level === "near" ? "bg-caution" : "bg-star";
  const track = level === "at" ? "bg-danger/15" : level === "near" ? "bg-caution/15" : "bg-star/[0.12]";
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-2 sm:grid-cols-[11rem_minmax(0,1fr)_9rem]">
      {/* Every cell is placed explicitly: auto-placement puts the row-pinned
          bar ahead of the label. */}
      <span className="col-start-1 row-start-1 text-sm text-body">{label}</span>
      <div
        className={clsx(
          "col-span-2 col-start-1 row-start-2 h-1.5 self-center overflow-hidden rounded-full sm:col-span-1 sm:col-start-2 sm:row-start-1",
          track,
        )}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={used}
        aria-valuetext={`${used.toLocaleString()}${unit} of ${max.toLocaleString()}${unit}`}
      >
        <div
          className={clsx("h-full origin-left rounded-full transition-transform duration-700 ease-out", fill)}
          style={{ transform: `scaleX(${pct / 100})` }}
        />
      </div>
      <span className="tabular col-start-2 row-start-1 text-right text-sm text-muted sm:col-start-3">
        <span className="text-strong">
          {used.toLocaleString()}
          {unit}
        </span>{" "}
        of {max.toLocaleString()}
        {unit}
      </span>
      {(level !== "ok" || hint) && (
        <p
          className={clsx(
            "col-span-2 col-start-1 row-start-3 text-xs sm:col-start-2 sm:row-start-2",
            level === "at" ? "text-danger" : level === "near" ? "text-caution" : "text-muted",
          )}
        >
          {level === "at" ? "Limit reached. " : level === "near" ? "Close to the limit. " : ""}
          {hint}
        </p>
      )}
    </div>
  );
}

/** A star as a space telescope records it: a point with six long diffraction
 *  spikes from the hexagonal mirror and two faint ones from the struts. The
 *  app's mark, and the sign of whatever is running right now. */
export function StarMark({ className, core = true }: { className?: string; core?: boolean }) {
  const long = [0, 60, 120];
  return (
    <svg viewBox="-12 -12 24 24" className={clsx("h-6 w-6", className)} aria-hidden>
      <g stroke="currentColor" strokeLinecap="round">
        {long.map((a) => (
          <line
            key={a}
            x1={-11}
            y1={0}
            x2={11}
            y2={0}
            strokeWidth={0.9}
            strokeOpacity={0.85}
            transform={`rotate(${a + 90})`}
          />
        ))}
        <line x1={-6} y1={0} x2={6} y2={0} strokeWidth={0.6} strokeOpacity={0.5} />
      </g>
      {core && <circle r={2.6} fill="currentColor" />}
    </svg>
  );
}

export function Wordmark({ className }: { className?: string }) {
  return (
    <span className={clsx("flex items-center gap-2", className)}>
      <StarMark className="h-6 w-6 text-strong" />
      <span className="display-wide text-lg leading-none">{__APP_NAME__}</span>
    </span>
  );
}
