// The nebula behind every page: a generated emission nebula, drawn by one
// fragment shader at a fraction of the screen's resolution and stretched — gas
// has no edges, so the softening is free and the cost stays small.
//
// Three noise fields stand in for the three emission lines (OIII teal,
// H-alpha amber, SII rose) with domain-warped fBm for the gas and a fourth
// field for the dark dust lanes. In the light theme the same density prints
// as a monochrome glass-plate negative.
//
// Budget rules: ~30 fps cap, paused while the tab is hidden, a single still
// frame under prefers-reduced-motion, and a CSS gradient if WebGL is missing.

import { useEffect, useRef } from "react";

import { onPulse, type Channel } from "../lib/nebula";
import { useTheme } from "../lib/theme";

const VERT = `
attribute vec2 p;
void main() { gl_Position = vec4(p, 0.0, 1.0); }
`;

const FRAG = `
precision mediump float;
uniform vec2 uRes;
uniform float uTime;
uniform float uDark;
uniform float uCalm;
uniform float uGain;
uniform vec3 uVoid;
uniform vec3 uO;
uniform vec3 uH;
uniform vec3 uS;
uniform vec3 uPulse;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float v = 0.0, a = 0.5;
  mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 5; i++) { v += a * noise(p); p = m * p; a *= 0.5; }
  return v;
}

void main() {
  vec2 uv = gl_FragCoord.xy / uRes.y;
  float t = uTime * 0.012;

  vec2 q = vec2(fbm(uv * 1.3 + t), fbm(uv * 1.3 + vec2(5.2, 1.3) - t));
  vec2 r = vec2(fbm(uv * 1.7 + 2.0 * q + vec2(1.7, 9.2) + t * 0.7),
                fbm(uv * 1.7 + 2.0 * q + vec2(8.3, 2.8) - t * 0.5));
  float base = fbm(uv * 1.15 + 2.4 * r);

  float o = smoothstep(0.38, 0.95, fbm(uv * 1.05 + 1.8 * r + vec2(3.1, 0.7)));
  float h = smoothstep(0.42, 1.0, base);
  float s = smoothstep(0.52, 1.0, fbm(uv * 2.2 + 2.6 * q + vec2(7.0, 4.0)));
  float dust = smoothstep(0.48, 0.82, fbm(uv * 2.8 + 3.0 * r + 11.0));

  vec3 gas = uO * o * 0.50 + uH * h * 0.62 + uS * s * 0.34;
  gas *= 1.0 - 0.72 * dust;
  // The pulse lights the gas that is there, not the whole sky.
  gas += uPulse * (0.08 + 0.92 * smoothstep(0.3, 0.95, base)) * (1.0 - 0.6 * dust);

  // A calmer band behind the reading column: the gas belongs in the margins.
  float cx = abs(gl_FragCoord.x / uRes.x - 0.5) * 2.0;
  gas *= mix(1.0, 0.18 + 0.82 * smoothstep(0.15, 0.95, cx), uCalm);
  gas *= uGain;

  // Stars: one per grid cell at most, few of them bright.
  vec2 g = uv * 58.0;
  vec2 id = floor(g);
  vec2 f = fract(g) - 0.5;
  float rnd = hash(id);
  vec2 off = (vec2(hash(id + 3.1), hash(id + 7.7)) - 0.5) * 0.7;
  float d = length(f - off);
  float tw = 0.7 + 0.3 * sin(uTime * 1.1 + rnd * 40.0);
  float star = step(0.978, rnd) * smoothstep(0.15, 0.0, d) * (0.25 + 0.75 * pow(hash(id + 1.3), 3.0)) * tw;

  vec3 col;
  if (uDark > 0.5) {
    col = uVoid + gas + vec3(star) * 0.9;
  } else {
    float lum = dot(gas, vec3(0.30, 0.52, 0.18));
    col = uVoid - vec3(0.055, 0.045, 0.040) * lum * 2.2 - vec3(star) * 0.35;
  }
  gl_FragColor = vec4(col, 1.0);
}
`;

function rgbVar(name: string): [number, number, number] {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
  const [r, g, b] = raw.split(/\s+/).map(Number);
  return [r / 255 || 0, g / 255 || 0, b / 255 || 0];
}

function compile(gl: WebGLRenderingContext, type: number, src: string) {
  const s = gl.createShader(type)!;
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    throw new Error(gl.getShaderInfoLog(s) ?? "shader failed");
  }
  return s;
}

/** Fixed behind the page. `calm` (0–1) dims the centre column for reading;
 *  `gain` scales the whole field (the landing page runs it hotter). */
export function NebulaField({ calm = 0.6, gain = 1, scale = 0.42 }: {
  calm?: number;
  gain?: number;
  scale?: number;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const { resolved } = useTheme();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const gl = canvas.getContext("webgl", { antialias: false, alpha: false });
    if (!gl || gl.isContextLost()) {
      canvas.dataset.fallback = "true";
      return;
    }
    delete canvas.dataset.fallback;

    let program: WebGLProgram;
    let vs: WebGLShader;
    let fs: WebGLShader;
    try {
      program = gl.createProgram()!;
      vs = compile(gl, gl.VERTEX_SHADER, VERT);
      fs = compile(gl, gl.FRAGMENT_SHADER, FRAG);
      gl.attachShader(program, vs);
      gl.attachShader(program, fs);
      gl.linkProgram(program);
      gl.useProgram(program);
    } catch {
      canvas.dataset.fallback = "true";
      return;
    }

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    const u = (n: string) => gl.getUniformLocation(program, n);
    const dark = resolved === "dark";
    gl.uniform1f(u("uDark"), dark ? 1 : 0);
    gl.uniform1f(u("uCalm"), calm);
    gl.uniform1f(u("uGain"), dark ? gain : gain * 0.9);
    gl.uniform3fv(u("uVoid"), rgbVar("void"));
    const colors = { oiii: rgbVar("oiii"), halpha: rgbVar("halpha"), sii: rgbVar("sii") };
    gl.uniform3fv(u("uO"), dark ? colors.oiii : [0.6, 0.6, 0.6]);
    gl.uniform3fv(u("uH"), dark ? colors.halpha : [0.7, 0.7, 0.7]);
    gl.uniform3fv(u("uS"), dark ? colors.sii : [0.5, 0.5, 0.5]);
    const uTime = u("uTime");
    const uRes = u("uRes");
    const uPulse = u("uPulse");

    const resize = () => {
      const w = Math.max(64, Math.round(window.innerWidth * scale));
      const h = Math.max(64, Math.round(window.innerHeight * scale));
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
      gl.uniform2f(uRes, w, h);
    };
    resize();
    window.addEventListener("resize", resize);

    // The pulse: a colour that decays back to nothing over about a second.
    const glow = [0, 0, 0];
    const off = onPulse((channel: Channel, amount: number) => {
      const c = channel === "star" ? [1, 1, 1] : colors[channel];
      const k = 0.14 * amount * (dark ? 1 : 0.6);
      for (let i = 0; i < 3; i++) glow[i] = Math.min(0.32, glow[i] + c[i] * k);
    });

    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const seed = 40 + Math.random() * 200;
    let raf = 0;
    let last = 0;
    let prev = performance.now();
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      if (now - last < 33) return; // ~30 fps is plenty for drifting gas
      last = now;
      const dt = (now - prev) / 1000;
      prev = now;
      const decay = Math.exp(-dt * 1.6);
      for (let i = 0; i < 3; i++) glow[i] *= decay;
      gl.uniform3fv(uPulse, glow);
      gl.uniform1f(uTime, seed + now / 1000);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    const draw = () => {
      gl.uniform3fv(uPulse, glow);
      gl.uniform1f(uTime, seed);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    const onVisibility = () => {
      cancelAnimationFrame(raf);
      if (!document.hidden && !still) raf = requestAnimationFrame(frame);
    };

    if (still) draw();
    else raf = requestAnimationFrame(frame);
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      cancelAnimationFrame(raf);
      off();
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", onVisibility);
      // Free what this run made, but keep the context: the same canvas is
      // reused when the effect runs again (theme change, StrictMode's double
      // mount), and a context lost on purpose never comes back.
      gl.deleteBuffer(buf);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
      gl.deleteProgram(program);
    };
  }, [resolved, calm, gain, scale]);

  return (
    <canvas
      ref={ref}
      aria-hidden
      // The gradient is the no-WebGL fallback: the same three lines, still.
      className="pointer-events-none fixed inset-0 -z-10 h-full w-full bg-void data-[fallback=true]:bg-[radial-gradient(60%_50%_at_12%_20%,rgb(var(--oiii)/0.16),transparent),radial-gradient(50%_60%_at_88%_70%,rgb(var(--halpha)/0.14),transparent),radial-gradient(40%_40%_at_70%_10%,rgb(var(--sii)/0.1),transparent)]"
    />
  );
}
