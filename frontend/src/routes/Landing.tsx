// The page before sign-in.
//
// Its argument is made by the product itself: the hero replays one question
// through the same run strip the app draws a live answer with, and the
// inspector section plays the same run across the nebula diagram. The words
// around them only name the parts. One section per screen, the hero alone on
// the first.

import clsx from "clsx";
import { Mail } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { ThemeToggle } from "../components/AppShell";
import { NebulaField } from "../components/NebulaField";
import { RunStrip } from "../components/chat/RunStrip";
import { Diagram } from "../components/pipeline/Diagram";
import { Wordmark } from "../components/ui";
import { useAuth } from "../lib/auth";
import {
  DEMO_END,
  DEMO_GRAPH,
  DEMO_QUESTION,
  DEMO_SOURCES,
  DEMO_WRITE,
  demoSteps,
  demoText,
} from "../lib/demo";
import { runStateByNode } from "../lib/pipeline";

const TYPING = DEMO_QUESTION.length * 26;

export default function Landing() {
  const { me } = useAuth();
  const main = me ? { to: "/chat", label: "Open the app" } : { to: "/signup", label: "Sign up" };

  return (
    <div className="relative min-h-full">
      <NebulaField calm={0.25} gain={1.2} />

      <header className="fixed inset-x-0 top-0 z-40 bg-void/80">
        <nav className="mx-auto flex h-16 max-w-[1200px] items-center gap-2 px-5 sm:px-8" aria-label="Main">
          <Link to="/" className="rounded-md" aria-label={`${__APP_NAME__}, home`}>
            <Wordmark />
          </Link>
          <div className="ml-8 hidden items-center gap-6 text-sm text-muted lg:flex">
            <a href="#searches" className={underline}>How it searches</a>
            <a href="#grounded" className={underline}>Grounding</a>
            <a href="#inspector" className={underline}>Inspector</a>
            <a href="#run-it" className={underline}>Self-hosting</a>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <div className="hidden md:block">
              <ThemeToggle />
            </div>
            {!me && (
              <Link to="/login" className={button(false)}>
                Sign in
              </Link>
            )}
            <Link to={main.to} className={button(true)}>
              {main.label}
            </Link>
          </div>
        </nav>
      </header>

      <main>
        <Hero main={main} />
        <SearchesSection />
        <ReadingSection />
        <GroundedSection />
        <InspectorSection />
        <FeaturesSection />
      </main>

      <Closing main={main} />
    </div>
  );
}

// -- shared pieces ---------------------------------------------------------------

const underline =
  "rounded-sm bg-[linear-gradient(currentColor,currentColor)] bg-[length:0%_1px] bg-left-bottom bg-no-repeat pb-0.5 " +
  "transition-[background-size,color] duration-200 ease-out hover:bg-[length:100%_1px] hover:text-strong";

const button = (primary: boolean, large = false) =>
  clsx(
    "inline-flex select-none items-center justify-center gap-2 whitespace-nowrap rounded-md font-medium",
    "transition-[transform,background-color,border-color] duration-150 ease-out hover:-translate-y-px active:translate-y-0 active:scale-[0.98]",
    large ? "h-12 px-5 text-base" : "h-9 px-3.5 text-sm",
    primary
      ? "bg-star text-star-ink hover:bg-star/90"
      : "border border-line/20 bg-plate/60 text-strong hover:border-line/40",
  );

/** One screen: the h2 at the top, its content under it. */
function Section({
  id,
  title,
  lede,
  aside,
  children,
}: {
  id: string;
  title: string;
  lede?: ReactNode;
  /** Shown beside the heading on wide screens, under it on narrow ones. */
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      aria-labelledby={`${id}-title`}
      className="relative flex min-h-[100svh] scroll-mt-0 flex-col justify-center pb-16 pt-24 sm:pb-20 sm:pt-[104px]"
    >
      <div className="mx-auto w-full max-w-[1200px] px-5 sm:px-8">
        <div className={clsx(aside && "grid items-end gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,30rem)]")}>
          <div>
            <h2 id={`${id}-title`} className="display max-w-[24ch] text-[2rem] leading-[1.08] sm:text-3xl">
              {title}
            </h2>
            {lede && <p className="mt-4 max-w-[60ch] text-lg leading-relaxed text-body">{lede}</p>}
          </div>
          {aside}
        </div>
        <div className="mt-12">{children}</div>
      </div>
    </section>
  );
}

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(
    () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false,
  );
  useEffect(() => {
    const media = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!media) return;
    const on = () => setReduced(media.matches);
    media.addEventListener("change", on);
    return () => media.removeEventListener("change", on);
  }, []);
  return reduced;
}

function useInView<T extends Element>(threshold = 0.35) {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        setInView(entry.isIntersecting);
        if (entry.isIntersecting) setSeen(true);
      },
      { threshold },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [threshold]);
  return { ref, inView, seen };
}

/** Play the demo run: `t` is ms since the question was sent (negative while
 *  it is still being typed). Paused while off screen; at rest under reduced
 *  motion. */
function useReplay(playing: boolean, { loop, typing = 0, hold = 3800 }: { loop: boolean; typing?: number; hold?: number }) {
  const reduced = usePrefersReducedMotion();
  const [t, setT] = useState(-typing);
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (reduced || !playing) return;
    let raf = 0;
    const origin = performance.now() - (t + typing);
    const cycle = typing + DEMO_END + hold;
    const tick = (now: number) => {
      let elapsed = now - origin;
      if (loop) elapsed %= cycle;
      else elapsed = Math.min(elapsed, typing + DEMO_END);
      // Quantised, so the strip re-renders twenty times a second, not sixty.
      setT(Math.floor((elapsed - typing) / 50) * 50);
      if (loop || elapsed < typing + DEMO_END) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // `t` is read once to resume where a pause left off.
    // eslint-disable-next-line
  }, [playing, reduced, loop, typing, hold, round]);
  const replay = () => {
    setT(-typing);
    setRound((r) => r + 1);
  };
  return { t: reduced ? DEMO_END : t, replay, reduced };
}

// -- the hero --------------------------------------------------------------------

function Hero({ main }: { main: { to: string; label: string } }) {
  return (
    <section className="relative flex min-h-[100svh] items-center pb-16 pt-24 lg:pt-[120px]" aria-labelledby="hero-title">
      <div className="mx-auto grid w-full max-w-[1200px] items-center gap-12 px-5 sm:px-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.08fr)] lg:gap-16">
        <div>
          <h1
            id="hero-title"
            className="display-wide max-w-[14ch] text-[2.5rem] leading-[1.02] animate-develop sm:text-[3.25rem] xl:text-[3.6rem]"
          >
            The document assistant that shows its work
          </h1>
          <p className="mt-6 max-w-[48ch] text-lg leading-relaxed text-body animate-develop [animation-delay:60ms]">
            Upload PDFs, slides and spreadsheets, then ask. You watch three searches run, and
            every claim in the answer cites the passage it came from.
          </p>
          <div className="mt-8 flex flex-wrap gap-3 animate-develop [animation-delay:120ms]">
            <Link to={main.to} className={button(true, true)}>
              {main.label}
            </Link>
            <a href={__SOURCE_URL__} target="_blank" rel="noreferrer" className={button(false, true)}>
              <GitHubMark className="h-4 w-4" />
              Read the source
            </a>
          </div>
          {/* The hard facts, docked under the hero's words. */}
          <dl className="mt-12 hidden max-w-[36rem] grid-cols-3 gap-6 animate-develop [animation-delay:180ms] sm:grid">
            <Fact value="3" label="searches on every question" />
            <Fact value="0.5" label="relevance score below which it refuses" />
            <Fact value="23" label="file types, scans included" />
          </dl>
        </div>
        <HeroRun />
      </div>
    </section>
  );
}

function Fact({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <dt className="sr-only">{label}</dt>
      <dd>
        <span className="block text-2xl font-semibold text-strong">{value}</span>
        <span className="mt-1 block text-sm leading-snug text-muted">{label}</span>
      </dd>
    </div>
  );
}

/** The app, answering: the question typed, the stages lighting in order, the
 *  answer developing and then fixing once the guard clears it. */
function HeroRun() {
  const { ref, inView } = useInView<HTMLDivElement>(0.2);
  const { t } = useReplay(inView, { loop: true, typing: TYPING });
  const typed = t < 0 ? DEMO_QUESTION.slice(0, Math.floor(((t + TYPING) / TYPING) * DEMO_QUESTION.length)) : DEMO_QUESTION;
  const text = demoText(t);
  const finished = t >= DEMO_END;

  return (
    <div ref={ref} className="animate-develop [animation-delay:120ms]">
      <p className="sr-only">
        An example run. Asked “{DEMO_QUESTION}”, the assistant screens the question, checks the
        documents cover it, runs vector, graph and keyword searches, merges and reranks the
        results, and answers: “Ana Ruiz founded Nordlicht Robotics, the company that makes the
        Pallet Pilot”, citing a product catalogue and a company history.
      </p>
      <div className="plate overflow-hidden shadow-lift" aria-hidden>
        <div className="flex items-center justify-between border-b border-line/10 px-5 py-3">
          <span className="text-sm font-semibold text-strong [font-stretch:110%]">Robotics notes</span>
          <span className="text-xs text-muted">3 documents</span>
        </div>

        <div className="flex min-h-[25rem] flex-col gap-5 p-5">
          <div className="flex justify-end">
            <p className="max-w-[85%] rounded-xl bg-plate-2 px-4 py-2.5 text-[15px] text-strong">
              {typed || " "}
              {t < 0 && <span className="ml-0.5 inline-block h-4 w-px translate-y-0.5 bg-strong motion-safe:animate-twinkle" />}
            </p>
          </div>

          {t >= 0 && (
            <>
              <RunStrip steps={demoSteps(t)} finished={finished} />
              {text ? (
                <p className={clsx("text-[15px] leading-relaxed text-body", finished ? "ink-fixed" : "ink-developing")}>
                  {text.startsWith("Ana Ruiz") ? (
                    <>
                      <strong className="font-semibold text-strong">Ana Ruiz</strong>
                      {text.slice("Ana Ruiz".length)}
                    </>
                  ) : (
                    text
                  )}
                </p>
              ) : (
                <p className="flex items-center gap-2 text-sm text-muted">
                  <span className="h-1.5 w-1.5 animate-twinkle rounded-full bg-strong" />
                  {t < 900 ? "Checking your documents cover this…" : t < DEMO_WRITE.from ? "Searching three ways…" : ""}
                </p>
              )}
              {finished && (
                <div className="flex flex-wrap items-center gap-2 animate-develop">
                  <span className="text-xs text-muted">Cites 2 of 6 passages</span>
                  {DEMO_SOURCES.map((s) => (
                    <span key={s.file} className="flex items-center gap-1.5 rounded-full bg-line/[0.07] px-2 py-0.5 text-xs text-body">
                      <span className={clsx("h-1.5 w-1.5 rounded-full", s.channel === "oiii" ? "bg-oiii" : "bg-halpha")} />
                      {s.file}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

// -- three searches --------------------------------------------------------------

const SEARCHES = [
  {
    dot: "bg-oiii",
    name: "By meaning",
    body: "Passages close to the question in meaning, even with none of its words.",
    example: "What did we write about warehouse robots?",
  },
  {
    dot: "bg-halpha",
    name: "By connection",
    body: "People, companies and events become a graph, so links between them can be followed.",
    example: "Who founded the company that makes the Pallet Pilot?",
  },
  {
    dot: "bg-sii",
    name: "By exact terms",
    body: "Part numbers, names and phrases, matched word for word.",
    example: "Where is PP-220 mentioned?",
  },
];

function SearchesSection() {
  return (
    <Section
      id="searches"
      title="Three searches on every question"
      lede="Search by meaning misses how things relate. An agent sends each question out three ways at once, then merges and reranks what comes back."
    >
      <div className="grid items-center gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <ul className="flex flex-col gap-8">
          {SEARCHES.map((s) => (
            <li key={s.name} className="grid grid-cols-[auto_1fr] gap-x-4">
              <span className={clsx("mt-2 h-2.5 w-2.5 rounded-full", s.dot)} aria-hidden />
              <div>
                <h3 className="text-lg font-semibold text-strong">{s.name}</h3>
                <p className="mt-1 max-w-[46ch] text-body">{s.body}</p>
                <p className="mt-2 text-sm text-muted">“{s.example}”</p>
              </div>
            </li>
          ))}
        </ul>
        <LanesDiagram />
      </div>
    </Section>
  );
}

/** One question in, the agent, three lanes in parallel, fused into one
 *  answer, with pulses running along the lanes in their own colours. */
function LanesDiagram() {
  const reduced = usePrefersReducedMotion();
  const lanes = [
    { y: 50, cls: "text-oiii", label: "Meaning", d: 0 },
    { y: 130, cls: "text-halpha", label: "Connections", d: 0.25 },
    { y: 210, cls: "text-sii", label: "Exact terms", d: 0.5 },
  ];
  const path = (y: number) => `M 150 130 C 190 130, 190 ${y}, 230 ${y} L 350 ${y} C 390 ${y}, 390 130, 430 130`;
  return (
    <div className="plate p-6" role="img" aria-label="A question goes to the agent, out along three searches at once, and back as one fused list.">
      <svg viewBox="0 0 560 260" className="block h-auto w-full" aria-hidden>
        <line x1={20} y1={130} x2={110} y2={130} className="stroke-line/30" strokeWidth={1} />
        <line x1={470} y1={130} x2={540} y2={130} className="stroke-line/30" strokeWidth={1} />
        {lanes.map((l) => (
          <g key={l.label} className={l.cls}>
            <path d={path(l.y)} fill="none" stroke="currentColor" strokeOpacity={0.45} strokeWidth={1.2} />
            <text x={290} y={l.y - 10} textAnchor="middle" className="fill-muted text-[12px]">
              {l.label}
            </text>
            {!reduced &&
              [0, 1].map((k) => (
                <circle key={k} r={3.2} fill="currentColor">
                  <animateMotion
                    dur="3s"
                    repeatCount="indefinite"
                    begin={`${l.d + k * 1.5}s`}
                    path={path(l.y)}
                    keyPoints="0;1"
                    keyTimes="0;1"
                    calcMode="linear"
                  />
                </circle>
              ))}
          </g>
        ))}
        <circle cx={20} cy={130} r={4} className="fill-muted" />
        <text x={20} y={156} textAnchor="middle" className="fill-muted text-[12px]">Question</text>
        <circle cx={130} cy={130} r={18} className="fill-plate stroke-strong" strokeWidth={1.2} />
        <circle cx={130} cy={130} r={5} className="fill-strong" />
        <text x={130} y={170} textAnchor="middle" className="fill-strong text-[12px] font-medium">Agent</text>
        <circle cx={450} cy={130} r={18} className="fill-plate stroke-strong" strokeWidth={1.2} />
        <circle cx={450} cy={130} r={5} className="fill-strong" />
        <text x={450} y={170} textAnchor="middle" className="fill-strong text-[12px] font-medium">Fuse and rerank</text>
        <circle cx={540} cy={130} r={4} className="fill-strong" />
        <text x={540} y={156} textAnchor="middle" className="fill-muted text-[12px]">Answer</text>
      </svg>
    </div>
  );
}

// -- reading a document ------------------------------------------------------------

const READ_STEPS = [
  { dot: "bg-strong", title: "Read", body: "PDF, Word, slides, spreadsheets, web pages and images. Scans go through OCR first." },
  { dot: "bg-oiii", title: "Split and index", body: "Cut into passages, each embedded for search by meaning." },
  { dot: "bg-halpha", title: "Map", body: "A model pulls out entities and relationships into your graph, linked to their passages." },
  { dot: "bg-halpha", title: "Tidy up", body: "Duplicates merge, and related clusters get summaries for broad questions." },
];

function ReadingSection() {
  return (
    <Section
      id="reading"
      title="Each file becomes passages and a graph"
      lede="Adding a document runs once, in the background. Its progress streams in stage by stage while you keep working."
      aside={<UploadCard />}
    >
      <ol className="relative grid gap-10 md:grid-cols-4 md:gap-8">
        <span aria-hidden className="absolute left-[5px] top-2 h-[calc(100%-1rem)] w-px bg-line/20 md:left-1 md:right-0 md:top-[5px] md:h-px md:w-auto" />
        {READ_STEPS.map((s) => (
          <li key={s.title} className="relative pl-8 md:pl-0 md:pt-10">
            <span aria-hidden className={clsx("absolute left-0 top-1 h-[11px] w-[11px] rounded-full ring-4 ring-void md:top-0", s.dot)} />
            <h3 className="text-lg font-semibold text-strong">{s.title}</h3>
            <p className="mt-2 text-body">{s.body}</p>
          </li>
        ))}
      </ol>
    </Section>
  );
}

/** An upload as the documents panel shows it, cycling: bytes going up, then
 *  the stages lighting in turn. */
function UploadCard() {
  const reduced = usePrefersReducedMotion();
  const [phase, setPhase] = useState(reduced ? 6 : 0);
  useEffect(() => {
    if (reduced) return;
    const id = window.setInterval(() => setPhase((p) => (p + 1) % 8), 480);
    return () => window.clearInterval(id);
  }, [reduced]);
  const stages = ["Read", "Chunk", "Embed", "Store", "Extract", "Connect"];
  const colours = ["text-strong", "text-strong", "text-oiii", "text-oiii", "text-halpha", "text-halpha"];
  return (
    <div className="plate w-full p-5" aria-hidden>
      <div className="flex items-center justify-between gap-3">
        <span className="truncate text-sm font-medium text-strong">company-history.docx</span>
        <span className="tabular text-xs text-muted">
          {phase >= 6 ? "Ready, 41 passages, 26 entities" : `${stages[Math.min(phase, 5)]}…`}
        </span>
      </div>
      <ol className="mt-4 grid grid-cols-6 gap-2">
        {stages.map((s, i) => (
          <li key={s} className={clsx("flex flex-col items-center gap-1.5", colours[i])}>
            <span
              className={clsx(
                "h-2 w-2 rounded-full transition-[background-color,opacity] duration-300",
                i < phase ? "bg-current" : i === phase ? "bg-current motion-safe:animate-twinkle" : "border border-current opacity-30",
              )}
            />
            <span className={clsx("text-xs", i <= phase ? "text-body" : "text-muted")}>{s}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

// -- grounded ---------------------------------------------------------------------

// Measured, not illustrative: the README's calibration run on a set of
// software-engineering notes, reranked with Cohere rerank-v4. The gate is 0.5.
const GATE = 0.5;
const SCORES = [
  { q: "Use case diagram and actors", score: 0.89 },
  { q: "Software requirements engineering", score: 0.7 },
  { q: "Write me a Python web scraper", score: 0.49 },
  { q: "Weather forecast tomorrow", score: 0.2 },
  { q: "What is 55 × 88?", score: 0.17 },
];

function GroundedSection() {
  return (
    <Section
      id="grounded"
      title="Answers only from your documents"
      lede="It answers from what you uploaded or says it cannot find it. A question your files do not cover is refused before any model runs."
    >
      <div className="grid items-start gap-12 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <figure className="plate p-6">
          <figcaption className="text-sm text-muted">
            Relevance scores from a test on software-engineering notes. Under 0.5, the question is refused.
          </figcaption>
          <ul className="mt-6 flex flex-col gap-5">
            {SCORES.map(({ q, score }) => {
              const passes = score >= GATE;
              return (
                <li key={q}>
                  <div className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="text-strong">{q}</span>
                    <span className="tabular shrink-0 text-muted">
                      {score.toFixed(2)}, {passes ? "answered" : "refused"}
                    </span>
                  </div>
                  <div className="relative mt-2 h-1.5 rounded-full bg-star/[0.1]">
                    <div
                      className={clsx("h-full rounded-full", passes ? "bg-star" : "bg-line/30")}
                      style={{ width: `${score * 100}%` }}
                    />
                    <span aria-hidden className="absolute -top-1.5 h-[18px] w-px bg-strong/70" style={{ left: `${GATE * 100}%` }} />
                  </div>
                </li>
              );
            })}
          </ul>
        </figure>

        <dl className="flex flex-col gap-7">
          <Point title="A relevance check first">
            On-topic questions scored 0.70 to 0.89 in this test, off-topic ones 0.11 to 0.20. A refused
            question costs no tokens.
          </Point>
          <Point title="No outside knowledge">
            The agent must search before it answers, and every claim needs a passage it can cite.
          </Point>
          <Point title="Guards on the way in and out">
            Prompt injection and pasted secrets are stopped. If an answer is withheld or rewritten, you
            are told why.
          </Point>
        </dl>
      </div>
    </Section>
  );
}

function Point({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-lg font-semibold text-strong">{title}</dt>
      <dd className="mt-1.5 max-w-[48ch] text-body">{children}</dd>
    </div>
  );
}

// -- the inspector: the page's one moment -------------------------------------------

function InspectorSection() {
  const { ref, seen } = useInView<HTMLDivElement>(0.4);
  const { t, replay, reduced } = useReplay(seen, { loop: false });
  const [selected, setSelected] = useState<string | null>("retrieval.graph");
  const runs = runStateByNode(t >= 0 ? demoSteps(t) : []);
  const node = DEMO_GRAPH.nodes.find((n) => n.name === selected);
  const done = t >= DEMO_END;

  return (
    <Section
      id="inspector"
      title="Every run, open to inspection"
      lede="The pipeline view draws a run as it happens. Each stage lights up as the run reaches it; select one to see what it did."
    >
      <div ref={ref} className="flex flex-col gap-4">
        <Diagram graph={DEMO_GRAPH} runs={runs} selected={selected} onSelect={setSelected} fit />
        <div className="plate flex flex-col items-start gap-x-6 gap-y-3 px-5 py-4 sm:flex-row sm:items-center" aria-live="polite">
          {node ? (
            <p className="min-w-0 flex-1 text-body">
              <span className="font-semibold text-strong">{node.label}.</span> {node.summary}
            </p>
          ) : (
            <p className="flex-1 text-muted">Select a stage in the diagram.</p>
          )}
          {!reduced && done && (
            <button type="button" onClick={replay} className={button(false)}>
              Watch it again
            </button>
          )}
        </div>
      </div>
    </Section>
  );
}

// -- features -------------------------------------------------------------------------

const MODES = ["Study", "Finance", "Legal", "Research", "Medical", "Code", "Business", "Writing", "Teaching", "Summarize"];

function FeaturesSection() {
  return (
    <Section id="features" title="Shelves, modes and models">
      <div className="grid items-start gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <dl className="flex flex-col gap-8">
          <Point title="A shelf for each subject">
            A maths textbook and a programming manual stay apart, each with its own graph.
          </Point>
          <Point title="Modes for the job">
            Study, Legal, Code and seven more. Each shelf remembers how it should be answered.
          </Point>
          <Point title="Your choice of model">
            Local open models through Ollama, or cloud models from Anthropic, Google, OpenAI and others.
          </Point>
          <Point title="Separate accounts">
            Every account has its own knowledge base. Nobody else's questions reach your documents.
          </Point>
        </dl>
        <ShelvesMock />
      </div>
    </Section>
  );
}

/** The shelf menu and the composer, as the app draws them. */
function ShelvesMock() {
  const shelves = [
    { name: "Maths textbook", files: 12, on: true },
    { name: "Robotics notes", files: 3, on: false },
    { name: "Lease contracts", files: 5, on: false },
  ];
  return (
    <div className="flex flex-col gap-3" aria-hidden>
      <div className="plate p-1.5">
        {shelves.map((s) => (
          <div
            key={s.name}
            className={clsx(
              "flex items-center gap-3 rounded-md px-3 py-2.5",
              s.on && "bg-line/[0.08]",
            )}
          >
            <span className={clsx("h-1.5 w-1.5 rounded-full", s.on ? "bg-strong" : "bg-transparent")} />
            <span className={clsx("flex-1 text-sm", s.on ? "font-medium text-strong" : "text-body")}>{s.name}</span>
            <span className="tabular text-xs text-muted">{s.files} documents</span>
          </div>
        ))}
      </div>
      <div className="plate p-1.5">
        <p className="px-3 pb-3 pt-2.5 text-[15px] text-muted">Ask Maths textbook a question</p>
        <div className="flex items-center gap-1.5 px-1.5 pb-1">
          {MODES.slice(0, 1).map((m) => (
            <span key={m} className="rounded-full bg-line/[0.07] px-2.5 py-1 text-xs text-body">
              {m}
            </span>
          ))}
          <span className="rounded-full bg-line/[0.07] px-2.5 py-1 text-xs text-body">Local model</span>
          <span className="ml-auto flex h-8 w-8 items-center justify-center rounded-full bg-star text-star-ink">
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.6">
              <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
        </div>
      </div>
    </div>
  );
}

// -- the close and the footer, one screen ----------------------------------------------

function Closing({ main }: { main: { to: string; label: string } }) {
  return (
    <footer id="run-it" aria-labelledby="run-it-title" className="relative flex min-h-[100svh] flex-col pb-8 pt-24 sm:pt-[120px]">
      <div className="mx-auto flex w-full max-w-[1200px] flex-1 flex-col px-5 sm:px-8">
        <div className="grid items-start gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
          <div>
            <h2 id="run-it-title" className="display-wide max-w-[14ch] text-[2.25rem] leading-[1.05] sm:text-[3rem]">
              Run it on your own machine
            </h2>
            <p className="mt-5 max-w-[46ch] text-lg leading-relaxed text-body">
              The whole stack runs in Docker: graph database, cache, API and this app. The README covers
              models, settings and production.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link to={main.to} className={button(true, true)}>
                {main.label}
              </Link>
              <a href={__SOURCE_URL__} target="_blank" rel="noreferrer" className={button(false, true)}>
                <GitHubMark className="h-4 w-4" />
                Read the source
              </a>
              {__CONTACT_EMAIL__ && (
                <a href={`mailto:${__CONTACT_EMAIL__}`} className={button(false, true)}>
                  <Mail className="h-4 w-4" />
                  Email us
                </a>
              )}
            </div>
          </div>
          <pre className="plate overflow-x-auto p-5 font-mono text-sm leading-relaxed text-strong">
            <code>
              <span className="text-muted"># get the code, then set passwords and keys</span>
              {"\n"}git clone {__SOURCE_URL__}.git
              {"\n"}cd agentic-graph-rag && cp .env.example .env
              {"\n\n"}
              <span className="text-muted"># local models, no keys</span>
              {"\n"}make setup PROFILE=local
              {"\n"}make up
              {"\n"}docker compose exec api alembic upgrade head
            </code>
          </pre>
        </div>

        <div className="mt-auto flex flex-wrap items-center justify-between gap-4 pt-16 text-sm text-muted">
          <span className="flex items-center gap-3">
            <Wordmark className="[&_span]:text-base" />
            <span>© {new Date().getFullYear()}</span>
          </span>
          <span className="flex flex-wrap gap-5">
            <a href="#searches" className={underline}>How it searches</a>
            <a href="#grounded" className={underline}>Grounding</a>
            <a href={__SOURCE_URL__} target="_blank" rel="noreferrer" className={underline}>
              Source code
            </a>
            <Link to="/privacy" className={underline}>Privacy</Link>
            <Link to="/terms" className={underline}>Terms</Link>
            {!__CONTACT_EMAIL__ && (
              <a href={`${__SOURCE_URL__}/issues`} target="_blank" rel="noreferrer" className={underline}>
                Report an issue
              </a>
            )}
          </span>
        </div>
      </div>
    </footer>
  );
}

/** Lucide dropped brand icons, so the mark is drawn here. */
function GitHubMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" className={className} fill="currentColor" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}
