// The run, drawn as a star cluster you can look around.
//
// World coordinates are the layout's: the question at (0, 0), one ring per
// level of depth. A camera maps them to the screen (screen = world × k +
// offset). Distances scale with the zoom; stars and their names do not, so
// coming closer spreads a branch out instead of blowing its labels up. Names
// appear as there is room for them: the stages always, calls and searches as
// you come closer, a passage's file when you are close, point at it, or open
// the search that found it.
//
// Motion: a new branch grows out of the star that holds it, a folded one sinks
// back into it, and a re-layout slides every star along its ring (positions
// are tweened in polar coordinates, so stars orbit rather than cut across).
// The camera glides to a selected star. Reduced motion keeps all of it still.

import clsx from "clsx";
import { FoldVertical, Maximize, Minus, Plus, UnfoldVertical } from "lucide-react";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";

import { pulse } from "../../lib/nebula";
import {
  GAP,
  layoutTree,
  readout,
  ringName,
  ROOT,
  stateAt,
  xy,
  type Layout,
  type Polar,
  type RunTree,
  type SkyNode,
  type SkyState,
} from "../../lib/runtree";

export interface Insets {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

interface Camera {
  x: number;
  y: number;
  k: number;
}

interface Shown extends Polar {
  /** 0 while growing in or sinking out, 1 when settled. */
  o: number;
}

const K_MIN = 0.2;
const K_MAX = 3.2;
const TEXT = { oiii: "text-oiii", halpha: "text-halpha", sii: "text-sii", star: "text-strong" } as const;
const STATE_WORD: Record<SkyState, string> = {
  idle: "not reached",
  running: "working",
  ok: "done",
  error: "failed",
  skipped: "did not run",
  hidden: "not found yet",
};

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const easeOut = (u: number) => 1 - Math.pow(1 - u, 4);
const easeInOut = (u: number) => (u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2);
const turn = (d: number) => ((((d + Math.PI) % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2)) - Math.PI;

export function useReducedMotion(): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  const [reduced, setReduced] = useState(() => window.matchMedia?.(query).matches ?? false);
  useEffect(() => {
    const media = window.matchMedia?.(query);
    if (!media) return;
    const on = () => setReduced(media.matches);
    media.addEventListener("change", on);
    return () => media.removeEventListener("change", on);
  }, []);
  return reduced;
}

/** Star positions as shown, chasing the layout's. */
function useOrbits(layout: Layout, tree: RunTree, reduced: boolean, resetKey: string): Map<string, Shown> {
  const [shown, setShown] = useState<Map<string, Shown>>(
    () => new Map([...layout.pos].map(([id, p]) => [id, { ...p, o: 1 }])),
  );
  const ref = useRef(shown);
  const key = useRef(resetKey);
  const lastTree = useRef(tree);

  useEffect(() => {
    const target = layout.pos;
    const prevTree = lastTree.current;
    lastTree.current = tree;
    let prev = ref.current;
    // A different run blooms out of its question rather than morphing out of
    // the last one: their stars share ids, not meaning.
    if (key.current !== resetKey) {
      key.current = resetKey;
      prev = new Map([[ROOT, { r: 0, a: -Math.PI / 2, o: 1 }]]);
    }
    if (reduced) {
      const next = new Map([...target].map(([id, p]) => [id, { ...p, o: 1 }]));
      ref.current = next;
      setShown(next);
      return;
    }

    const parentIn = (t: RunTree, id: string) => t.nodes.get(id)?.parent ?? null;
    const from = new Map<string, Shown>();
    const to = new Map<string, Shown>();
    const delay = new Map<string, number>();
    for (const [id, p] of target) {
      let f = prev.get(id);
      if (!f) {
        let up = parentIn(tree, id);
        let hops = 1;
        while (up && !prev.has(up)) {
          up = parentIn(tree, up);
          hops++;
        }
        const src = up ? prev.get(up)! : { r: 0, a: p.a, o: 0 };
        f = { r: src.r, a: src.r < 1 ? p.a : src.a, o: 0 };
        const siblings = tree.nodes.get(tree.nodes.get(id)?.parent ?? "")?.children ?? [];
        delay.set(id, (hops - 1) * 90 + Math.min(240, Math.max(0, siblings.indexOf(id)) * 14));
      }
      from.set(id, f);
      to.set(id, { ...p, o: 1 });
    }
    for (const [id, f] of prev) {
      if (target.has(id)) continue;
      let up = parentIn(prevTree, id);
      while (up && !target.has(up)) up = parentIn(prevTree, up);
      if (!up) continue;
      const dst = target.get(up)!;
      from.set(id, f);
      to.set(id, { r: dst.r, a: dst.r < 1 ? f.a : dst.a, o: 0 });
    }

    const D = 640;
    const t0 = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      let done = true;
      const next = new Map<string, Shown>();
      for (const [id, f] of from) {
        const g = to.get(id)!;
        const u = clamp((now - t0 - (delay.get(id) ?? 0)) / D, 0, 1);
        if (u < 1) done = false;
        else if (g.o === 0) continue; // sunk back into its parent
        const e = easeOut(u);
        next.set(id, { r: f.r + (g.r - f.r) * e, a: f.a + turn(g.a - f.a) * e, o: f.o + (g.o - f.o) * e });
      }
      ref.current = next;
      setShown(next);
      if (!done) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // `tree` travels with `layout`, which is derived from it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout, reduced, resetKey]);

  return shown;
}

interface Props {
  tree: RunTree;
  collapsed: Set<string>;
  onToggle: (id: string, open?: boolean) => void;
  onOpenAll: () => void;
  onFoldAll: () => void;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** Replay time in ms; null shows the run as recorded. */
  t: number | null;
  live: boolean;
  /** Changes when a different run (or pipeline) is shown: refit and bloom. */
  resetKey: string;
  /** Room the floating plates take, so the cluster fits beside them. */
  insets: Insets;
  label: string;
  /** Drawn over the sky, inside the same frame (the plates). */
  children?: ReactNode;
}

export function Sky({
  tree,
  collapsed,
  onToggle,
  onOpenAll,
  onFoldAll,
  selected,
  onSelect,
  t,
  live,
  resetKey,
  insets,
  label,
  children,
}: Props) {
  const reduced = useReducedMotion();
  const wrap = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });

  useLayoutEffect(() => {
    const el = wrap.current!;
    const measure = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const layout = useMemo(() => layoutTree(tree, collapsed), [tree, collapsed]);
  const shown = useOrbits(layout, tree, reduced, resetKey);

  const states = useMemo(() => {
    const out = new Map<string, SkyState>();
    for (const n of tree.nodes.values()) out.set(n.id, stateAt(tree, n, t, live));
    return out;
  }, [tree, t, live]);

  // Ignite the page's nebula in a star's colour as it starts working, live or
  // on replay.
  const lastStates = useRef(new Map<string, SkyState>());
  useEffect(() => {
    for (const [id, s] of states) {
      const node = tree.nodes.get(id)!;
      if (s === "running" && lastStates.current.get(id) !== "running" && node.kind === "step") {
        pulse(node.channel, node.depth <= 1 ? 0.55 : 0.75);
      }
    }
    lastStates.current = states;
  }, [states, tree]);

  // -- camera ------------------------------------------------------------------

  const [cam, setCamState] = useState<Camera>({ x: 0, y: 0, k: 0.7 });
  const camRef = useRef(cam);
  const setCam = useCallback((c: Camera) => {
    camRef.current = c;
    setCamState(c);
  }, []);
  const flight = useRef(0);
  const fly = useCallback(
    (to: Camera, ms = 650) => {
      cancelAnimationFrame(flight.current);
      if (reduced || ms === 0) return setCam(to);
      const from = camRef.current;
      const t0 = performance.now();
      const step = (now: number) => {
        const u = clamp((now - t0) / ms, 0, 1);
        const e = easeInOut(u);
        setCam({
          x: from.x + (to.x - from.x) * e,
          y: from.y + (to.y - from.y) * e,
          k: Math.exp(Math.log(from.k) + (Math.log(to.k) - Math.log(from.k)) * e),
        });
        if (u < 1) flight.current = requestAnimationFrame(step);
      };
      flight.current = requestAnimationFrame(step);
    },
    [reduced, setCam],
  );
  useEffect(() => () => cancelAnimationFrame(flight.current), []);

  const free = useMemo(
    () => ({
      x: insets.left,
      y: insets.top,
      w: Math.max(120, size.w - insets.left - insets.right - (size.w < 640 ? 56 : 0)),
      h: Math.max(120, size.h - insets.top - insets.bottom),
    }),
    [insets.left, insets.top, insets.right, insets.bottom, size.w, size.h],
  );
  const freeRef = useRef(free);
  freeRef.current = free;
  const layoutRef = useRef(layout);
  layoutRef.current = layout;

  const fitCamera = useCallback((l: Layout, f: typeof free): Camera => {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const p of l.pos.values()) {
      const [x, y] = xy(p);
      minX = Math.min(minX, x);
      maxX = Math.max(maxX, x);
      minY = Math.min(minY, y);
      maxY = Math.max(maxY, y);
    }
    // Names stick out past the outermost stars by a screen-sized amount, so
    // reserve it before scaling.
    const k = clamp(Math.min((f.w - 230) / Math.max(1, maxX - minX), (f.h - 110) / Math.max(1, maxY - minY)), K_MIN, 1.3);
    // On a phone the whole run would shrink past reading. Stop at a size
    // where the stages read, centred on the question; the rest is a drag away.
    if (f.w < 700 && k < 0.46) return { k: 0.46, x: f.x + f.w / 2, y: f.y + f.h / 2 };
    return { k, x: f.x + f.w / 2 - ((minX + maxX) / 2) * k, y: f.y + f.h / 2 - ((minY + maxY) / 2) * k + 6 };
  }, []);

  // Until the reader moves the camera, it keeps the whole run in view. It is
  // compared with where it was last sent, not where it is: mid-flight, a new
  // aim close to the current position would otherwise be dropped and the old
  // flight would land on the old aim.
  const userMoved = useRef(false);
  const aim = useRef<Camera | null>(null);
  const fittedKey = useRef<string | null>(null);
  useEffect(() => {
    if (size.w === 0) return;
    const target = fitCamera(layout, free);
    if (fittedKey.current !== resetKey) {
      const first = fittedKey.current === null;
      fittedKey.current = resetKey;
      userMoved.current = false;
      aim.current = target;
      fly(target, first ? 0 : 720);
      return;
    }
    if (userMoved.current) return;
    const a = aim.current;
    if (a && Math.abs(target.k - a.k) / a.k < 0.01 && Math.hypot(target.x - a.x, target.y - a.y) < 2) return;
    aim.current = target;
    fly(target, 560);
  }, [layout, free, size.w, resetKey, fitCamera, fly]);

  // Bring a selected star into the free part of the sky, close enough to read
  // its branch.
  useEffect(() => {
    if (!selected) return;
    const p = layoutRef.current.pos.get(selected);
    const node = tree.nodes.get(selected);
    if (!p || !node) return;
    const f = freeRef.current;
    const c = camRef.current;
    const [wx, wy] = xy(p);
    const k = node.depth >= 2 && c.k < 0.8 ? 0.8 : c.k;
    const sx = wx * c.k + c.x;
    const sy = wy * c.k + c.y;
    const inside = sx > f.x + 70 && sx < f.x + f.w - 70 && sy > f.y + 50 && sy < f.y + f.h - 50;
    if (inside && k === c.k) return;
    userMoved.current = true;
    fly({ k, x: f.x + f.w / 2 - wx * k, y: f.y + f.h / 2 - wy * k });
    // Only a new selection moves the camera; the layout settling under it
    // does not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  const zoomBy = useCallback(
    (factor: number) => {
      const f = freeRef.current;
      const c = camRef.current;
      const k = clamp(c.k * factor, K_MIN, K_MAX);
      const mx = f.x + f.w / 2;
      const my = f.y + f.h / 2;
      userMoved.current = true;
      fly({ k, x: mx - ((mx - c.x) / c.k) * k, y: my - ((my - c.y) / c.k) * k }, 260);
    },
    [fly],
  );
  const fitNow = useCallback(() => {
    userMoved.current = false;
    aim.current = fitCamera(layoutRef.current, freeRef.current);
    fly(aim.current, 560);
  }, [fly, fitCamera]);

  // -- pointer: drag to pan, pinch or wheel to zoom ------------------------------

  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ x: number; y: number; cx: number; cy: number; moved: boolean } | null>(null);
  const pinch = useRef<{ d: number; mx: number; my: number; cam: Camera } | null>(null);
  const swallowClick = useRef(false);
  const [grabbing, setGrabbing] = useState(false);

  const local = (e: { clientX: number; clientY: number }) => {
    const r = svg.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const mx = e.clientX - r.left;
      const my = e.clientY - r.top;
      const c = camRef.current;
      const delta = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
      const k = clamp(c.k * Math.exp(-delta * (e.ctrlKey ? 0.01 : 0.0017)), K_MIN, K_MAX);
      cancelAnimationFrame(flight.current);
      userMoved.current = true;
      setCam({ k, x: mx - ((mx - c.x) / c.k) * k, y: my - ((my - c.y) / c.k) * k });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [setCam]);

  function onPointerDown(e: React.PointerEvent<SVGSVGElement>) {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    swallowClick.current = false;
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    cancelAnimationFrame(flight.current);
    if (pointers.current.size === 1) {
      drag.current = { x: p.x, y: p.y, cx: camRef.current.x, cy: camRef.current.y, moved: false };
    } else if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      pinch.current = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, cam: camRef.current };
      drag.current = null;
      for (const id of pointers.current.keys()) svg.current!.setPointerCapture(id);
    }
  }

  function onPointerMove(e: React.PointerEvent<SVGSVGElement>) {
    if (!pointers.current.has(e.pointerId)) return;
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    const pz = pinch.current;
    if (pz && pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()];
      const k = clamp(pz.cam.k * (Math.hypot(a.x - b.x, a.y - b.y) / pz.d), K_MIN, K_MAX);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const wx = (pz.mx - pz.cam.x) / pz.cam.k;
      const wy = (pz.my - pz.cam.y) / pz.cam.k;
      userMoved.current = true;
      swallowClick.current = true;
      setCam({ k, x: mx - wx * k, y: my - wy * k });
      return;
    }
    const d = drag.current;
    if (!d) return;
    const dx = p.x - d.x;
    const dy = p.y - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 5) return;
    if (!d.moved) {
      // Captured only once it is a drag, so a plain click still reaches the
      // star under the pointer.
      d.moved = true;
      svg.current!.setPointerCapture(e.pointerId);
      setGrabbing(true);
    }
    userMoved.current = true;
    setCam({ ...camRef.current, x: d.cx + dx, y: d.cy + dy });
  }

  function onPointerUp(e: React.PointerEvent<SVGSVGElement>) {
    if (drag.current?.moved) swallowClick.current = true;
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) pinch.current = null;
    if (pointers.current.size === 0) {
      drag.current = null;
      setGrabbing(false);
    }
  }

  function onKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (e.target !== e.currentTarget) return;
    const c = camRef.current;
    const pan = (x: number, y: number) => {
      e.preventDefault();
      userMoved.current = true;
      fly({ ...c, x: c.x + x, y: c.y + y }, 180);
    };
    if (e.key === "ArrowLeft") pan(90, 0);
    else if (e.key === "ArrowRight") pan(-90, 0);
    else if (e.key === "ArrowUp") pan(0, 90);
    else if (e.key === "ArrowDown") pan(0, -90);
    else if (e.key === "+" || e.key === "=") zoomBy(1.3);
    else if (e.key === "-" || e.key === "_") zoomBy(1 / 1.3);
    else if (e.key === "0") fitNow();
  }

  // -- what to draw ----------------------------------------------------------------

  const [hovered, setHovered] = useState<string | null>(null);
  const k = cam.k;
  // The question's label keeps inside the stages' ring, so it never runs into
  // a stage's name: fewer characters a line, and a third line, when small.
  const narrow = size.w > 0 && size.w < 640;
  const rootSize = narrow ? 13 : 15;
  const wrapAt = clamp(Math.floor((2 * ((layout.rings[1] ?? 240) * k - 30)) / (rootSize * 0.58)), 14, 28);

  // A passage's size is its score against its siblings', since each search
  // scores on its own scale.
  const scoreScale = useMemo(() => {
    const out = new Map<string, number>();
    for (const n of tree.nodes.values()) {
      const scores = n.children.map((c) => tree.nodes.get(c)!.passage?.score ?? 0);
      const top = Math.max(0, ...scores);
      for (const c of n.children) {
        const s = tree.nodes.get(c)!.passage?.score;
        if (s !== undefined && s !== null && top > 0) out.set(c, clamp(s / top, 0, 1));
      }
    }
    return out;
  }, [tree]);

  const selectedNode = selected ? tree.nodes.get(selected) : undefined;
  const focusParent = selectedNode?.kind === "passage" ? selectedNode.parent : selected;

  const drawn = [...shown.entries()].filter(([id]) => tree.nodes.has(id));
  const at = (id: string) => shown.get(id);

  // Same passage, found by more than one search of a call: drawn as a faint
  // thread between them, which is what fusion rewards.
  const threads = useMemo(() => {
    const groups = new Map<string, string[]>();
    for (const id of layout.visible) {
      const n = tree.nodes.get(id)!;
      if (n.kind !== "passage") continue;
      const call = tree.nodes.get(n.parent!)!.parent ?? "";
      const key = `${call}|${n.passage!.chunkId}`;
      groups.set(key, [...(groups.get(key) ?? []), id]);
    }
    const out: [string, string][] = [];
    for (const ids of groups.values()) for (let i = 0; i < ids.length - 1; i++) out.push([ids[i], ids[i + 1]]);
    return out;
  }, [layout, tree]);
  const lit = (s: SkyState | undefined) => s === "ok" || s === "running" || s === "error";


  return (
    <div
      ref={wrap}
      className="absolute inset-0 overflow-hidden outline-none"
      tabIndex={0}
      role="group"
      aria-roledescription="star map"
      aria-label={`${label}. Drag or use the arrow keys to look around, scroll or press plus and minus to zoom, 0 to fit.`}
      onKeyDown={onKeyDown}
    >
      <svg
        ref={svg}
        width={size.w}
        height={size.h}
        // The sky fades out under the app header and the title, so a star
        // flown up there never sits on top of their text.
        className={clsx(
          "block touch-none select-none [mask-image:linear-gradient(to_bottom,transparent_44px,#000_150px)]",
          grabbing ? "cursor-grabbing" : "cursor-grab",
        )}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onClickCapture={(e) => {
          if (swallowClick.current) {
            e.stopPropagation();
            swallowClick.current = false;
          }
        }}
        onClick={(e) => {
          if (e.target === e.currentTarget || (e.target as Element).getAttribute("data-sky") === "ground") onSelect(null);
        }}
        aria-hidden={false}
      >
        <defs>
          {(["oiii", "halpha", "sii", "star"] as const).map((c) => (
            <radialGradient key={c} id={`sky-gas-${c}`}>
              <stop offset="0%" stopColor={`rgb(var(--${c}))`} stopOpacity={0.42} />
              <stop offset="40%" stopColor={`rgb(var(--${c}))`} stopOpacity={0.14} />
              <stop offset="100%" stopColor={`rgb(var(--${c}))`} stopOpacity={0} />
            </radialGradient>
          ))}
          {/* Two layers of background stars that drift slower than the
              cluster when you drag: depth, without a second picture. */}
          <StarLayer id="sky-far" tile={520} count={34} seed={7} cam={cam} depth={0.18} />
          <StarLayer id="sky-near" tile={760} count={22} seed={19} cam={cam} depth={0.42} />
        </defs>
        <rect data-sky="ground" width="100%" height="100%" fill="url(#sky-far)" className="text-strong" opacity={0.5} />
        <rect data-sky="ground" width="100%" height="100%" fill="url(#sky-near)" className="text-strong" opacity={0.7} />

        <g transform={`translate(${cam.x} ${cam.y}) scale(${k})`}>
          {/* The graticule. The stages' ring runs all the way round, named in
              the gap at the top; deeper rings are drawn only where they hold
              stars, like orbits, and named where they begin. */}
          <g aria-hidden className="pointer-events-none">
            {layout.rings.slice(1).map((r, i) => {
              const depth = i + 1;
              const name = ringName(tree, layout, depth);
              if (!name) return null;
              let a0 = -Math.PI / 2 + GAP / 2;
              let a1 = -Math.PI / 2 - GAP / 2 + Math.PI * 2;
              if (depth > 1) {
                const on = layout.visible.filter((id) => tree.nodes.get(id)!.depth === depth).map((id) => layout.pos.get(id)!.a);
                const pad = 26 / r;
                a0 = Math.min(...on) - pad;
                a1 = Math.max(...on) + pad;
              }
              const [x0, y0] = xy({ r, a: a0 });
              const [x1, y1] = xy({ r, a: a1 });
              // A deeper ring is named where it begins, and only on the empty
              // template, where it teaches the shape; on a run, the stars'
              // own names say what each ring holds.
              const [nx, ny] = depth === 1 ? [0, -r] : xy({ r, a: a0 - 6 / r });
              const ccw = Math.sin(a0);
              const named = depth === 1 || (tree.template && k >= 0.45);
              return (
                <g key={depth}>
                  <path
                    d={`M ${x0} ${y0} A ${r} ${r} 0 ${a1 - a0 > Math.PI ? 1 : 0} 1 ${x1} ${y1}`}
                    fill="none"
                    className="stroke-line"
                    strokeOpacity={0.16}
                    strokeDasharray="1 6"
                    strokeLinecap="round"
                    vectorEffect="non-scaling-stroke"
                  />
                  {named && (
                    <g transform={`translate(${nx} ${ny}) scale(${1 / k})`}>
                      <text
                        y={4}
                        textAnchor={depth === 1 || Math.abs(ccw) < 0.3 ? "middle" : ccw > 0 ? "start" : "end"}
                        className="fill-muted text-[11px]"
                        style={{ paintOrder: "stroke" }}
                        stroke="rgb(var(--void))"
                        strokeOpacity={0.85}
                        strokeWidth={3}
                      >
                        {name}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>

          {/* Gas: every star that has worked lights the space around it in
              its line, brighter and wider the longer it worked. */}
          <g aria-hidden className="pointer-events-none mix-blend-multiply dark:mix-blend-screen">
            {drawn.map(([id, p]) => {
              const node = tree.nodes.get(id)!;
              const s = states.get(id);
              if (node.kind === "passage" || node.depth > 3 || !lit(s)) return null;
              const [x, y] = xy(p);
              const ms = node.step?.duration_ms ?? tree.duration;
              const r = node.kind === "root" ? 170 : 64 + Math.min(86, Math.log10((ms ?? 0) + 1) * 24);
              return (
                <circle
                  key={id}
                  cx={x}
                  cy={y}
                  r={r}
                  fill={`url(#sky-gas-${node.channel})`}
                  opacity={p.o * (node.channel === "star" ? 0.55 : 0.95)}
                  className={clsx(s === "running" && "animate-twinkle")}
                />
              );
            })}
          </g>

          <g aria-hidden className="pointer-events-none">
            {threads.map(([a, b]) => {
              const pa = at(a);
              const pb = at(b);
              if (!pa || !pb || states.get(a) === "hidden" || states.get(b) === "hidden") return null;
              const hot = [a, b].includes(hovered ?? "") || [a, b].includes(selected ?? "");
              const [x0, y0] = xy(pa);
              const [x1, y1] = xy(pb);
              const [cx, cy] = xy({ r: Math.max(pa.r, pb.r) + 46, a: pa.a + turn(pb.a - pa.a) / 2 });
              return (
                <path
                  key={`${a}~${b}`}
                  d={`M ${x0} ${y0} Q ${cx} ${cy} ${x1} ${y1}`}
                  fill="none"
                  className="stroke-strong transition-[stroke-opacity] duration-200"
                  strokeOpacity={(hot ? 0.7 : 0.16) * Math.min(pa.o, pb.o)}
                  strokeDasharray="2 4"
                  vectorEffect="non-scaling-stroke"
                />
              );
            })}

            {/* Filaments from each star to the ones it started. */}
            {drawn.map(([id, p]) => {
              const node = tree.nodes.get(id)!;
              if (!node.parent) return null;
              const pp = at(node.parent);
              if (!pp) return null;
              const s = states.get(id);
              if (s === "hidden") return null;
              const d = filament(pp, p);
              const on = lit(s);
              return (
                <g key={id}>
                  <path
                    d={d}
                    fill="none"
                    className={clsx("transition-[stroke-opacity] duration-500", on ? "stroke-strong" : "stroke-line")}
                    strokeOpacity={p.o * (node.kind === "passage" ? 0.22 : on ? 0.42 : 0.2)}
                    vectorEffect="non-scaling-stroke"
                  />
                  {s === "running" && !reduced && (
                    <path
                      d={d}
                      fill="none"
                      stroke="currentColor"
                      className={clsx("motion-travel", TEXT[node.channel])}
                      strokeWidth={1.6}
                      strokeLinecap="round"
                      strokeDasharray="6 18"
                      vectorEffect="non-scaling-stroke"
                      style={{ animation: "filament 900ms linear infinite" }}
                    />
                  )}
                </g>
              );
            })}
          </g>

          {/* Stars, in reading order: root first, every star before the ones
              it started. That is also the Tab order. */}
          {layout.visible.concat(drawn.map(([id]) => id).filter((id) => !layout.pos.has(id))).map((id) => {
            const p = at(id);
            const node = tree.nodes.get(id);
            if (!p || !node) return null;
            const s = states.get(id) ?? "idle";
            const isSel = selected === id;
            const isHover = hovered === id;
            // A small sky names everything; a busy one names more as you
            // come closer.
            const few = layout.visible.length <= 24;
            const near =
              (node.depth <= 1 && k >= 0.3) || few || (node.depth === 2 ? k >= 0.5 : k >= 0.8);
            const showLabel =
              (node.kind === "root" && k >= 0.36) ||
              isSel ||
              isHover ||
              (node.kind === "passage" ? k >= 1.6 || node.parent === focusParent : near);
            const folded = collapsed.has(id) ? node.children.length : 0;
            return (
              <Star
                key={id}
                node={node}
                p={p}
                k={k}
                state={s}
                selected={isSel}
                showLabel={showLabel}
                showReadout={showLabel && (node.kind === "passage" || node.kind === "root" || k >= 0.55 || isSel || isHover)}
                readout={node.kind === "root" ? rootReadout(tree, s, t) : readout(node, s)}
                folded={folded}
                weight={scoreScale.get(id) ?? 0.6}
                wrapAt={wrapAt}
                rootSize={rootSize}
                narrow={narrow}
                onSelect={onSelect}
                onToggle={onToggle}
                onHover={setHovered}
                exiting={!layout.pos.has(id)}
              />
            );
          })}
        </g>
      </svg>

      {/* Zoom and fold, mid-right like a chart's own controls; they step
          aside for the detail plate. */}
      <div
        className="pointer-events-none absolute inset-y-0 right-3 z-10 flex items-center transition-transform duration-300 ease-drawer"
        style={{ transform: `translateX(${-insets.right}px)` }}
      >
        <div className="plate pointer-events-auto flex flex-col gap-0.5 p-1 shadow-lift">
          <Control label="Zoom in" onClick={() => zoomBy(1.35)}>
            <Plus className="h-4 w-4" />
          </Control>
          <Control label="Zoom out" onClick={() => zoomBy(1 / 1.35)}>
            <Minus className="h-4 w-4" />
          </Control>
          <Control label="Fit the run in view" onClick={fitNow}>
            <Maximize className="h-4 w-4" />
          </Control>
          <span className="mx-1.5 my-1 h-px bg-line/10" aria-hidden />
          <Control label="Open every branch" onClick={onOpenAll}>
            <UnfoldVertical className="h-4 w-4" />
          </Control>
          <Control label="Fold to the stages" onClick={onFoldAll}>
            <FoldVertical className="h-4 w-4" />
          </Control>
        </div>
      </div>

      {children}
    </div>
  );
}

function rootReadout(tree: RunTree, s: SkyState, t: number | null): string {
  if (tree.template) return "";
  if (s === "running" && t === null) return "running";
  return "";
}

function Control({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="grid h-8 w-8 place-items-center rounded-md text-muted transition-[color,background-color,transform] duration-150 hover:bg-line/[0.07] hover:text-strong active:scale-[0.94]"
    >
      {children}
    </button>
  );
}

/** A tiling field of faint points, offset by a fraction of the camera's pan. */
function StarLayer({ id, tile, count, seed, cam, depth }: { id: string; tile: number; count: number; seed: number; cam: Camera; depth: number }) {
  const points = useMemo(() => {
    let s = seed;
    const rnd = () => {
      s = (s * 16807) % 2147483647;
      return s / 2147483647;
    };
    return Array.from({ length: count }, () => ({ x: rnd() * tile, y: rnd() * tile, r: 0.4 + Math.pow(rnd(), 3) * 1.1, o: 0.25 + rnd() * 0.6 }));
  }, [tile, count, seed]);
  return (
    <pattern
      id={id}
      width={tile}
      height={tile}
      patternUnits="userSpaceOnUse"
      patternTransform={`translate(${cam.x * depth} ${cam.y * depth})`}
    >
      {points.map((p, i) => (
        <circle key={i} cx={p.x} cy={p.y} r={p.r} fill="currentColor" opacity={p.o} />
      ))}
    </pattern>
  );
}

/** A filament from a star to one it started. Out of the core it runs straight;
 *  between rings it bends along both stars' angles, the way a radial tree
 *  draws its links. */
function filament(p: Polar, c: Polar): string {
  const [x0, y0] = xy(p);
  const [x1, y1] = xy(c);
  if (p.r < 1) return `M ${x0} ${y0} L ${x1} ${y1}`;
  const mid = (p.r + c.r) / 2;
  const [ax, ay] = xy({ r: mid, a: p.a });
  const [bx, by] = xy({ r: mid, a: c.a });
  return `M ${x0} ${y0} C ${ax} ${ay}, ${bx} ${by}, ${x1} ${y1}`;
}

interface StarProps {
  node: SkyNode;
  p: Shown;
  k: number;
  state: SkyState;
  selected: boolean;
  showLabel: boolean;
  showReadout: boolean;
  readout: string;
  /** Children hidden by folding. */
  folded: number;
  /** A passage's score against its siblings', 0..1. */
  weight: number;
  /** How many characters of the question fit on a line inside the stages' ring. */
  wrapAt: number;
  rootSize: number;
  /** A phone: names sit above or below their stars, never off to the side. */
  narrow: boolean;
  exiting: boolean;
  onSelect: (id: string) => void;
  onToggle: (id: string, open?: boolean) => void;
  onHover: (id: string | null) => void;
}

const Star = memo(function Star({
  node,
  p,
  k,
  state,
  selected,
  showLabel,
  showReadout,
  readout,
  folded,
  weight,
  wrapAt,
  rootSize,
  narrow,
  exiting,
  onSelect,
  onToggle,
  onHover,
}: StarProps) {
  const [x, y] = xy(p);
  const hidden = state === "hidden";
  const root = node.kind === "root";
  const passage = node.kind === "passage";
  const dim = state === "idle" || state === "skipped";
  const color = state === "error" ? "text-danger" : TEXT[node.channel];

  // Magnitude: the longer a stage worked, the larger its star.
  const ms = node.step?.duration_ms ?? 0;
  const r = root
    ? 8
    : passage
      ? 1.5 + weight * 2
      : state === "running"
        ? 5
        : state === "ok" || state === "error"
          ? 3 + Math.min(4.5, Math.log10(ms + 1) * 1.3)
          : 3.2;

  // Names sit on the outward side of their star, so neighbours on a ring do
  // not stack their labels on each other.
  // A star whose branch is open names itself on the inward side instead,
  // away from the children fanning out beyond it.
  // An agent's call sits close to the agent, so its name goes above or below
  // it rather than back toward it.
  const inward = node.depth >= 2 && node.children.length > 0 && folded === 0;
  const c = Math.cos(p.a) * (inward ? -1 : 1);
  const s = Math.sin(p.a) * (inward ? -1 : 1);
  const sideways = !root && !narrow && Math.abs(c) >= 0.42 && !(inward && node.depth === 2);
  const anchor = sideways ? (c > 0 ? "start" : "end") : "middle";
  const lx = sideways ? (c > 0 ? r + 9 : -(r + 9)) : 0;
  // Off to the side the name trails outward; at the top and bottom it sits
  // outward too, above a star in the upper half and below one in the lower.
  const below = root || s >= 0;
  const ly = sideways ? (showReadout && readout ? -2 : 4) : below ? r + 16 : -(r + (showReadout && readout ? 22 : 9));
  const size = root ? rootSize : node.depth <= 1 ? 12.5 : passage ? 11 : 12;
  const words = root ? wrap(node.label, wrapAt, 3) : [node.label];
  const hasKids = node.children.length > 0;

  const activate = () => {
    onSelect(node.id);
    if (folded) onToggle(node.id, true);
  };

  return (
    <g transform={`translate(${x} ${y}) scale(${1 / k})`} opacity={p.o}>
      <g
        role="button"
        tabIndex={hidden || exiting ? -1 : 0}
        aria-hidden={hidden || exiting || undefined}
        aria-pressed={selected}
        aria-expanded={hasKids ? folded === 0 : undefined}
        aria-label={`${node.label}: ${STATE_WORD[state]}${readout ? `, ${readout}` : ""}${folded ? `, ${folded} more inside` : ""}`}
        className={clsx(
          "group cursor-pointer outline-none transition-[opacity,transform] duration-300 ease-out",
          color,
          hidden && "pointer-events-none",
        )}
        style={{ opacity: hidden ? 0 : 1, transform: hidden ? "scale(0.5)" : "scale(1)" }}
        onClick={activate}
        onDoubleClick={() => hasKids && onToggle(node.id)}
        onPointerEnter={() => onHover(node.id)}
        onPointerLeave={() => onHover(null)}
        onFocus={() => onHover(node.id)}
        onBlur={() => onHover(null)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            e.stopPropagation();
            activate();
          } else if (e.key === "ArrowRight" && hasKids) {
            e.preventDefault();
            e.stopPropagation();
            onToggle(node.id, true);
          } else if (e.key === "ArrowLeft" && hasKids) {
            e.preventDefault();
            e.stopPropagation();
            onToggle(node.id, false);
          }
        }}
      >
        <circle r={passage ? 11 : 20} fill="transparent" />

        {/* The reticle: a selected star, framed the way a finder frames it. */}
        <g
          aria-hidden
          className={clsx(
            "text-strong transition-opacity duration-200 ease-out",
            selected ? "opacity-100" : "opacity-0 group-hover:opacity-50 group-focus-visible:opacity-100",
          )}
        >
          <circle r={r + 9} fill="none" stroke="currentColor" strokeOpacity={0.6} strokeWidth={1} />
          {[0, 90, 180, 270].map((a) => (
            <line key={a} x1={r + 12} x2={r + 17} y1={0} y2={0} stroke="currentColor" strokeWidth={1} transform={`rotate(${a})`} />
          ))}
        </g>

        {/* Working: six long spikes from the mirror, two faint from the struts. */}
        {state === "running" && (
          <g aria-hidden className="pointer-events-none animate-twinkle" stroke="currentColor" strokeLinecap="round">
            {[90, 150, 210].map((a) => (
              <line key={a} x1={-(r + 12)} x2={r + 12} y1={0} y2={0} strokeWidth={0.9} strokeOpacity={0.85} transform={`rotate(${a})`} />
            ))}
            <line x1={-(r + 5)} x2={r + 5} y1={0} y2={0} strokeWidth={0.6} strokeOpacity={0.5} />
          </g>
        )}

        {/* Folded: a dotted orbit says there is more inside. */}
        {folded > 0 && (
          <circle r={r + 5} fill="none" stroke="currentColor" strokeOpacity={0.5} strokeDasharray="1.5 2.5" strokeWidth={1} aria-hidden />
        )}

        <circle
          r={r}
          fill={dim ? "rgb(var(--void))" : "currentColor"}
          stroke="currentColor"
          strokeOpacity={state === "skipped" ? 0.35 : dim ? 0.55 : 1}
          strokeDasharray={state === "skipped" ? "2 2" : undefined}
          strokeWidth={1}
          className="transition-[r] duration-500 ease-out"
        />

        {showLabel && (
          <g
            className={clsx(
              "pointer-events-none [&_text]:[pointer-events:fill]",
              dim ? "fill-muted" : state === "error" ? "fill-danger" : passage ? "fill-body" : "fill-strong",
            )}
            // A thin halo in the sky's own colour keeps names legible over
            // gas and filaments, the way a printed star chart does.
            style={{ paintOrder: "stroke" }}
            stroke="rgb(var(--void))"
            strokeOpacity={0.85}
            strokeWidth={3.5}
            strokeLinejoin="round"
          >
            <text
              x={lx}
              y={ly}
              textAnchor={anchor}
              style={{ fontSize: size, fontWeight: root ? 620 : node.depth <= 1 ? 560 : 500, fontStretch: root ? "112%" : undefined }}
            >
              {words.map((w, i) => (
                <tspan key={i} x={lx} dy={i === 0 ? 0 : size * 1.2}>
                  {w}
                </tspan>
              ))}
              {folded > 0 && !root && <tspan className="fill-muted" style={{ fontWeight: 400 }}>{` +${folded}`}</tspan>}
            </text>
            {showReadout && readout && (
              <text
                x={lx}
                y={ly + (root ? size * 1.2 * (words.length - 1) + 17 : 14)}
                textAnchor={anchor}
                className="fill-muted"
                style={{ fontSize: 10.5, fontVariantNumeric: "tabular-nums" }}
              >
                {readout}
              </text>
            )}
          </g>
        )}
      </g>
    </g>
  );
});

/** Break a label into at most `lines` lines of about `width` characters,
 *  as evenly as it will go, so no word is left alone on the last line. */
function wrap(text: string, width: number, lines: number): string[] {
  const first = greedy(text, width, lines);
  if (first.join(" ").length < text.length || first.length < 2) return first;
  for (let w = Math.ceil(text.length / first.length); w < width; w++) {
    const even = greedy(text, w, first.length);
    if (even.join(" ").length === text.length) return even;
  }
  return first;
}

function greedy(text: string, width: number, lines: number): string[] {
  const out: string[] = [];
  let line = "";
  for (const word of text.split(/\s+/)) {
    if (!line) line = word;
    else if ((line + " " + word).length <= width) line += " " + word;
    else {
      out.push(line);
      line = word;
      if (out.length === lines) break;
    }
  }
  if (line && out.length < lines) out.push(line);
  if (out.length === lines && out.join(" ").length < text.length) {
    out[lines - 1] = `${out[lines - 1].slice(0, width - 1).trimEnd()}…`;
  }
  return out;
}
