import type { MetricDef } from "@/lib/api/normalise";
import type { EvalQuestionConfig } from "@/lib/api/types";
import { pct, ratio } from "@/lib/format";

/** MRR and nDCG are scores on 0 to 1, not shares of anything, so they are not printed as percentages. */
const SCORES = new Set(["mrr_at_10", "ndcg_at_10"]);

export function isPct(def: MetricDef): boolean {
  return def.unit === "ratio" && !SCORES.has(def.key);
}

export function unitOf(def: MetricDef): string {
  if (def.unit === "ms") return "ms";
  return isPct(def) ? "%" : "";
}

/** The scale a metric is printed on, for a row or axis caption. */
export function scaleOf(def: MetricDef): string {
  if (def.unit === "ms") return "ms";
  return isPct(def) ? "%" : "0 to 1";
}

export function fmtMetric(def: MetricDef, v: number | null | undefined): string {
  if (v == null) return "—";
  if (def.unit === "ms") return String(Math.round(v));
  return isPct(def) ? pct(v) : ratio(v);
}

/** A signed number in the metric's own scale: "+5.0", "−0.187". */
export function fmtSigned(def: MetricDef, v: number | null | undefined): string {
  if (v == null) return "—";
  const sign = v > 0 ? "+" : v < 0 ? "−" : "±";
  const a = Math.abs(v);
  if (def.unit === "ms") return `${sign}${Math.round(a)}`;
  return `${sign}${isPct(def) ? (a * 100).toFixed(1) : a.toFixed(3)}`;
}

/** Unit of a difference: percentage points for shares, nothing for scores. */
export function diffUnit(def: MetricDef): string {
  if (def.unit === "ms") return "ms";
  return isPct(def) ? "pts" : "";
}

export function fmtP(p: number | null | undefined): string {
  if (p == null) return "p not stored";
  return p < 0.001 ? "p < 0.001" : `p = ${p.toFixed(3)}`;
}

/** Whether the system declined to answer, wherever the run recorded it. Null when no answer was generated. */
export function abstainedOf(pc: EvalQuestionConfig | undefined): boolean | null {
  if (!pc) return null;
  if (typeof pc.abstained === "boolean") return pc.abstained;
  const a = pc.answer;
  if (a && typeof a === "object" && typeof a.abstained === "boolean") return a.abstained;
  return null;
}

export function hasAnswer(pc: EvalQuestionConfig | undefined): boolean {
  return pc != null && (pc.answer != null || typeof pc.abstained === "boolean");
}

export const UNANSWERABLE = "unanswerable";

export function typeLabel(t: string): string {
  return t.replace(/_/g, " ");
}

/** Upper bound for an axis: 1, 2 or 5 times a power of ten. */
export function niceCeil(v: number): number {
  if (!(v > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (v <= m * p) return m * p;
  return 10 * p;
}

/** Push labels apart along y so none overprints another, keeping them above `floor`. Mutates and returns a sorted copy. */
export function spread<T extends { y: number }>(items: T[], gap: number, floor: number): T[] {
  const out = items.map((i) => ({ ...i })).sort((a, b) => a.y - b.y);
  for (let i = 1; i < out.length; i++) {
    const prev = out[i - 1] as T;
    const cur = out[i] as T;
    if (cur.y - prev.y < gap) cur.y = prev.y + gap;
  }
  for (let i = out.length - 1; i >= 0; i--) {
    const cur = out[i] as T;
    const next = out[i + 1];
    const limit = next ? next.y - gap : floor;
    if (cur.y > limit) cur.y = limit;
  }
  return out;
}

/** The plain numbers in an object of unknown shape, for fields the run format leaves open. */
export function plainNumbers(v: unknown): [string, number][] {
  if (!v || typeof v !== "object") return [];
  return Object.entries(v as Record<string, unknown>).filter((e): e is [string, number] => typeof e[1] === "number" && Number.isFinite(e[1]));
}
