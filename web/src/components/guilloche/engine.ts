import { mulberry32 } from "@/lib/hash";

/**
 * Generative guilloche. A rosette is a stack of concentric bands; each band is K strands of an
 * envelope-modulated sine wrapped around a circle, plus a hypotrochoid at the centre. The strands
 * are dealt into two interleaved sets, A and B, which is what lets the figure show the pipeline:
 *
 *   idle        both sets drift together, slowly
 *   retrieving  the sets separate and counter-rotate (BM25 against dense), B inked in seal red
 *   fused       B is pulled back into phase with A and the two lock into one rosette
 *   settled     motion stops, the line sharpens, a seal ring is struck
 *   abstained   motion stops with the sets still apart: the rosette never closes
 *
 * Everything is seeded, so a question always draws the same figure.
 */

export type GuillocheState = "idle" | "retrieving" | "fused" | "settled" | "abstained";
export type GuillocheShape = "rosette" | "band";

interface Band {
  /** Centre radius and amplitude, as fractions of the figure radius. */
  r: number;
  amp: number;
  freq: number;
  strands: number;
  /** "lace": phases spread over the full turn. "ribbon": a narrow sheaf of near-parallel lines. */
  kind: "lace" | "ribbon";
  spread: number;
  envM: number;
  envDepth: number;
  /** Integer phase multiplier: keeps every band in lock when the two sets are in lock. */
  mul: number;
  steps: number;
}

interface Spec {
  lobes: number;
  bands: Band[];
  /** Hypotrochoid: a/b = p/q in lowest terms, drawn over q turns. */
  rosette: { r: number; p: number; q: number; d: number };
  edgeFreq: number;
}

export interface Palette {
  a: string;
  b: string;
  seal: string;
  mute: string;
}

interface Dyn {
  pa: number;
  pb: number;
  va: number;
  vb: number;
  split: number;
  energy: number;
  sharp: number;
  seal: number;
  hot: number;
}

const TARGET: Record<GuillocheState, { va: number; vb: number; split: number; energy: number; sharp: number; seal: number; hot: number; lock: boolean }> = {
  idle: { va: 0.05, vb: 0.05, split: 0, energy: 0, sharp: 0.35, seal: 0, hot: 0, lock: true },
  retrieving: { va: 0.5, vb: -0.38, split: 1, energy: 1, sharp: 0.2, seal: 0, hot: 1, lock: false },
  fused: { va: 0.14, vb: 0.14, split: 0, energy: 0.35, sharp: 0.6, seal: 0, hot: 0, lock: true },
  settled: { va: 0, vb: 0, split: 0, energy: 0, sharp: 1, seal: 1, hot: 0, lock: true },
  abstained: { va: 0, vb: 0, split: 0.75, energy: 0, sharp: 0.45, seal: 0, hot: 0, lock: false },
};

const TAU = Math.PI * 2;

function pick<T>(r: () => number, xs: readonly T[]): T {
  return xs[Math.floor(r() * xs.length)] as T;
}

export function makeSpec(seed: number): Spec {
  const r = mulberry32(seed || 1);
  const lobes = pick(r, [6, 7, 8, 9, 10, 11, 12, 14]);
  const radii = [0.845, 0.64, 0.455];
  const bands: Band[] = radii.map((radius, i) => {
    const kind = i === 1 ? pick(r, ["ribbon", "lace"] as const) : i === 0 ? "lace" : pick(r, ["lace", "ribbon"] as const);
    const freq = lobes * (i === 0 ? pick(r, [2, 3, 4]) : i === 1 ? pick(r, [1, 2, 3]) : pick(r, [1, 2]));
    return {
      r: radius,
      amp: (i === 0 ? 0.075 : 0.085) + r() * 0.025,
      freq,
      strands: kind === "lace" ? pick(r, [6, 8, 10]) : pick(r, [8, 10, 12]),
      kind,
      spread: 0.5 + r() * 0.7,
      envM: lobes * pick(r, i === 0 ? [1, 1, 2] : [0, 1, 1]),
      envDepth: 0.35 + r() * 0.5,
      mul: (i % 2 === 0 ? 1 : -1) * pick(r, [1, 1, 2]),
      steps: Math.min(900, Math.max(360, freq * 14)),
    };
  });
  const q = pick(r, [3, 4, 5, 7].filter((x) => gcd(x, lobes) === 1 && x < lobes));
  return {
    lobes,
    bands,
    rosette: { r: 0.3, p: lobes, q: q || 1, d: 0.55 + r() * 0.5 },
    edgeFreq: lobes * pick(r, [6, 8]),
  };
}

function gcd(a: number, b: number): number {
  return b ? gcd(b, a % b) : a;
}

function wrapPi(x: number): number {
  let y = (x + Math.PI) % TAU;
  if (y < 0) y += TAU;
  return y - Math.PI;
}

export class GuillocheEngine {
  private spec: Spec;
  private dyn: Dyn = { pa: 0, pb: 0, va: 0.05, vb: 0.05, split: 0, energy: 0, sharp: 0.35, seal: 0, hot: 0 };
  private state: GuillocheState = "idle";
  private w = 0;
  private h = 0;
  private dpr = 1;

  constructor(
    private readonly ctx: CanvasRenderingContext2D,
    private shape: GuillocheShape,
    seed: number,
    private palette: Palette,
  ) {
    this.spec = makeSpec(seed);
    // Start each figure at its own angle so two rosettes on a page never match.
    this.dyn.pa = this.dyn.pb = (seed % 360) * (Math.PI / 180);
  }

  setSeed(seed: number) {
    this.spec = makeSpec(seed);
  }

  setState(state: GuillocheState) {
    this.state = state;
  }

  setPalette(p: Palette) {
    this.palette = p;
  }

  resize(w: number, h: number, dpr: number) {
    this.w = w;
    this.h = h;
    this.dpr = dpr;
  }

  /** Jump straight to the resting values of the current state (reduced motion, first paint). */
  snap() {
    const t = TARGET[this.state];
    const d = this.dyn;
    d.va = t.va;
    d.vb = t.vb;
    d.split = t.split;
    d.energy = t.energy;
    d.sharp = t.sharp;
    d.seal = t.seal;
    d.hot = t.hot;
    if (t.lock) d.pb = d.pa;
  }

  /** True when nothing would change on the next frame, so the loop can stop. */
  get resting(): boolean {
    const t = TARGET[this.state];
    const d = this.dyn;
    return (
      t.va === 0 &&
      t.vb === 0 &&
      Math.abs(d.va) < 0.002 &&
      Math.abs(d.vb) < 0.002 &&
      Math.abs(d.split - t.split) < 0.004 &&
      Math.abs(d.sharp - t.sharp) < 0.004 &&
      Math.abs(d.seal - t.seal) < 0.004 &&
      Math.abs(d.hot - t.hot) < 0.004 &&
      (!t.lock || Math.abs(wrapPi(d.pb - d.pa)) < 0.002)
    );
  }

  step(dt: number) {
    const t = TARGET[this.state];
    const d = this.dyn;
    const k = (rate: number) => 1 - Math.exp(-dt * rate);
    d.va += (t.va - d.va) * k(2.2);
    d.vb += (t.vb - d.vb) * k(2.2);
    d.split += (t.split - d.split) * k(this.state === "fused" ? 2.6 : 3.2);
    d.energy += (t.energy - d.energy) * k(2.4);
    d.sharp += (t.sharp - d.sharp) * k(2);
    d.seal += (t.seal - d.seal) * k(3.5);
    d.hot += (t.hot - d.hot) * k(this.state === "retrieving" ? 5 : 2.2);
    d.pa += d.va * dt;
    d.pb += d.vb * dt;
    if (t.lock) {
      // Phase lock: pull B onto A by the short way round.
      const diff = wrapPi(d.pb - d.pa);
      d.pb = d.pa + diff * Math.exp(-dt * 4.5);
    }
  }

  draw() {
    const { ctx, w, h, dpr } = this;
    if (!w || !h) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.lineJoin = "round";
    if (this.shape === "rosette") this.drawRosette();
    else this.drawBand();
  }

  private strokeSet(set: 0 | 1, alpha: number, width: number) {
    const { ctx, dyn, palette } = this;
    ctx.lineWidth = width;
    if (set === 0) {
      ctx.strokeStyle = palette.a;
      ctx.globalAlpha = alpha;
    } else if (this.state === "abstained" && dyn.hot < 0.05) {
      ctx.strokeStyle = palette.mute;
      ctx.globalAlpha = alpha * 0.9;
    } else if (dyn.hot > 0.02) {
      // Two passes: the engraved colour fading out under the seal colour fading in.
      ctx.strokeStyle = palette.a;
      ctx.globalAlpha = alpha * (1 - dyn.hot);
      ctx.stroke();
      ctx.strokeStyle = palette.b;
      ctx.globalAlpha = alpha * dyn.hot * 0.92;
    } else {
      ctx.strokeStyle = palette.a;
      ctx.globalAlpha = alpha;
    }
    ctx.stroke();
  }

  private drawRosette() {
    const { ctx, w, h, dyn, spec } = this;
    const cx = w / 2;
    const cy = h / 2;
    const R = Math.min(w, h) / 2 - 1;
    const alpha = 0.5 + dyn.sharp * 0.36;
    const width = 0.55 + dyn.sharp * 0.2;
    const breathe = 1 + dyn.energy * 0.22;

    // Outer intaglio edge: two rules and a fine scallop between them.
    ctx.globalAlpha = alpha * 0.9;
    ctx.strokeStyle = this.palette.a;
    ctx.lineWidth = width;
    for (const rr of [0.995, 0.955]) {
      ctx.beginPath();
      ctx.arc(cx, cy, R * rr, 0, TAU);
      ctx.stroke();
    }
    for (let s = 0; s < 2; s++) {
      ctx.beginPath();
      const steps = 720;
      for (let i = 0; i <= steps; i++) {
        const th = (i / steps) * TAU;
        const rr = R * (0.975 + 0.014 * Math.sin(spec.edgeFreq * th + s * Math.PI + dyn.pa * 2));
        const x = cx + rr * Math.cos(th);
        const y = cy + rr * Math.sin(th);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    for (let bi = 0; bi < spec.bands.length; bi++) {
      const b = spec.bands[bi] as Band;
      const sign = bi % 2 === 0 ? 1 : -1;
      for (let set = 0 as 0 | 1; set < 2; set = (set + 1) as 0 | 1) {
        const phase = (set === 0 ? dyn.pa : dyn.pb) * b.mul;
        const radius = R * (b.r + (set === 1 ? sign * dyn.split * b.amp * 0.42 : 0));
        const amp = R * b.amp * breathe * (set === 1 ? 1 - dyn.split * 0.18 : 1);
        ctx.beginPath();
        for (let k = set; k < b.strands; k += 2) {
          const off = b.kind === "lace" ? (k / b.strands) * TAU : (k / (b.strands - 1) - 0.5) * b.spread;
          const lift = b.kind === "ribbon" ? (k / (b.strands - 1) - 0.5) * R * b.amp * 0.9 : 0;
          for (let i = 0; i <= b.steps; i++) {
            const th = (i / b.steps) * TAU;
            const env = b.envM ? 1 - b.envDepth * (0.5 + 0.5 * Math.cos(b.envM * th - dyn.pa * 0.6 * sign)) : 1;
            const rr = radius + lift + amp * env * Math.sin(b.freq * th + off + phase);
            const x = cx + rr * Math.cos(th);
            const y = cy + rr * Math.sin(th);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
        }
        this.strokeSet(set, alpha, width);
      }
    }

    // Centre: a hypotrochoid, one copy per set so the split reads at the core too.
    const { p, q, d, r } = spec.rosette;
    const a = 1;
    const b2 = q / p;
    const scale = (R * r) / (a - b2 + d * b2);
    const turns = q;
    const steps = Math.min(2400, turns * 220);
    for (let set = 0 as 0 | 1; set < 2; set = (set + 1) as 0 | 1) {
      if (set === 1 && dyn.split < 0.02) break;
      const rot = set === 0 ? dyn.pa * 0.5 : dyn.pa * 0.5 + wrapPi(dyn.pb - dyn.pa) * 0.5 + dyn.split * (Math.PI / p);
      ctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const t = (i / steps) * TAU * turns;
        const x0 = (a - b2) * Math.cos(t) + d * b2 * Math.cos(((a - b2) / b2) * t);
        const y0 = (a - b2) * Math.sin(t) - d * b2 * Math.sin(((a - b2) / b2) * t);
        const x = cx + scale * (x0 * Math.cos(rot) - y0 * Math.sin(rot));
        const y = cy + scale * (x0 * Math.sin(rot) + y0 * Math.cos(rot));
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      this.strokeSet(set, alpha * (set === 1 ? dyn.split : 1), width);
    }

    // The seal: struck once the answer is in.
    if (dyn.seal > 0.01) {
      ctx.strokeStyle = this.palette.seal;
      ctx.globalAlpha = dyn.seal * 0.9;
      const grow = 1 + (1 - dyn.seal) * 0.05;
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 0.548 * grow, 0, TAU);
      ctx.stroke();
      ctx.lineWidth = 0.6;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 0.535 * grow, 0, TAU);
      ctx.stroke();
      ctx.beginPath();
      const ticks = spec.lobes * 4;
      for (let i = 0; i < ticks; i++) {
        const th = (i / ticks) * TAU + dyn.pa * 0.5;
        const r1 = R * 0.535 * grow;
        const r2 = R * (i % 4 === 0 ? 0.516 : 0.526) * grow;
        ctx.moveTo(cx + r1 * Math.cos(th), cy + r1 * Math.sin(th));
        ctx.lineTo(cx + r2 * Math.cos(th), cy + r2 * Math.sin(th));
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  private drawBand() {
    const { ctx, w, h, dyn, spec } = this;
    const alpha = 0.5 + dyn.sharp * 0.36;
    const width = 0.55 + dyn.sharp * 0.2;
    const mid = h / 2;
    const A = h / 2 - 1.5;
    // One lobe is about 2.2 band-heights wide, so the strip reads the same at any length.
    const lobesAcross = Math.max(2, Math.round(w / (h * 2.2)));
    const bands = spec.bands.slice(0, 2);
    const step = 2;

    ctx.strokeStyle = this.palette.a;
    ctx.globalAlpha = alpha * 0.8;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(0, 0.5);
    ctx.lineTo(w, 0.5);
    ctx.moveTo(0, h - 0.5);
    ctx.lineTo(w, h - 0.5);
    ctx.stroke();

    for (let bi = 0; bi < bands.length; bi++) {
      const b = bands[bi] as Band;
      const f = (b.freq / spec.lobes) * (bi === 0 ? 2 : 1) * lobesAcross;
      const sign = bi % 2 === 0 ? 1 : -1;
      for (let set = 0 as 0 | 1; set < 2; set = (set + 1) as 0 | 1) {
        const phase = (set === 0 ? dyn.pa : dyn.pb) * b.mul * 3;
        const shift = set === 1 ? sign * dyn.split * A * 0.16 : 0;
        const amp = A * (bi === 0 ? 0.86 : 0.6) * (1 + dyn.energy * 0.08) * (set === 1 ? 1 - dyn.split * 0.2 : 1);
        ctx.beginPath();
        for (let k = set; k < b.strands; k += 2) {
          const off = b.kind === "lace" ? (k / b.strands) * TAU : (k / (b.strands - 1) - 0.5) * b.spread * 1.6;
          for (let x = 0; x <= w + step; x += step) {
            const u = (x / w) * TAU;
            const env = 1 - b.envDepth * (0.5 + 0.5 * Math.cos(lobesAcross * u - dyn.pa * sign));
            const y = mid + shift + amp * env * Math.sin(f * u + off + phase);
            if (x === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
        }
        this.strokeSet(set, alpha, width);
      }
    }
    ctx.globalAlpha = 1;
  }
}
