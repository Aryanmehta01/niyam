import type { CorpusStatsWire, EvalComparison, EvalConfigResult, EvalRun, MetricWire, RetrievalConfig } from "./types";
import { RETRIEVAL_CONFIGS } from "./types";

/* ---------- metrics ---------- */

export interface Metric {
  value: number;
  lo: number | null;
  hi: number | null;
}

export function metric(w: MetricWire | undefined): Metric | null {
  if (w == null) return null;
  if (typeof w === "number") return Number.isFinite(w) ? { value: w, lo: null, hi: null } : null;
  const value = w.value ?? w.mean;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const lo = w.ci?.[0] ?? w.ci_low ?? null;
  const hi = w.ci?.[1] ?? w.ci_high ?? null;
  return { value, lo, hi };
}

export type MetricGroup = "retrieval" | "answers" | "latency_ms";

export interface MetricDef {
  key: string;
  group: MetricGroup;
  label: string;
  short: string;
  /** Other spellings the eval harness might use for the same number. */
  aliases: string[];
  unit: "ratio" | "ms";
  /** Which direction is an improvement. */
  better: "higher" | "lower";
  note: string;
}

export const METRICS: MetricDef[] = [
  { key: "recall_at_1", group: "retrieval", label: "Recall@1", short: "R@1", aliases: ["recall@1", "recall_1"], unit: "ratio", better: "higher", note: "Gold passage is the top result." },
  { key: "recall_at_5", group: "retrieval", label: "Recall@5", short: "R@5", aliases: ["recall@5", "recall_5"], unit: "ratio", better: "higher", note: "Share of gold passages found in the top 5." },
  { key: "recall_at_10", group: "retrieval", label: "Recall@10", short: "R@10", aliases: ["recall@10", "recall_10"], unit: "ratio", better: "higher", note: "Share of gold passages found in the top 10." },
  { key: "hit_at_5", group: "retrieval", label: "Hit@5", short: "Hit@5", aliases: ["hit@5", "hit_5", "hit_rate_at_5"], unit: "ratio", better: "higher", note: "At least one gold passage in the top 5." },
  { key: "mrr_at_10", group: "retrieval", label: "MRR@10", short: "MRR", aliases: ["mrr@10", "mrr_10", "mrr"], unit: "ratio", better: "higher", note: "Mean reciprocal rank of the first gold passage." },
  { key: "ndcg_at_10", group: "retrieval", label: "nDCG@10", short: "nDCG", aliases: ["ndcg@10", "ndcg_10", "ndcg"], unit: "ratio", better: "higher", note: "Rank-discounted gain over the top 10." },
  { key: "faithfulness", group: "answers", label: "Faithfulness", short: "Faith.", aliases: [], unit: "ratio", better: "higher", note: "Ragas: share of answer claims supported by the retrieved context." },
  { key: "citation_precision", group: "answers", label: "Citation precision", short: "Cit. P", aliases: [], unit: "ratio", better: "higher", note: "Shown citations whose quote verifies and whose chunk is relevant." },
  { key: "answer_correctness", group: "answers", label: "Answer correctness", short: "Correct", aliases: ["correctness"], unit: "ratio", better: "higher", note: "LLM-judged against the reference answer, rubric in the repo." },
  { key: "abstention_precision", group: "answers", label: "Abstention precision", short: "Abst. P", aliases: ["abstain_precision"], unit: "ratio", better: "higher", note: "Of the questions it refused, how many were truly unanswerable." },
  { key: "abstention_recall", group: "answers", label: "Abstention recall", short: "Abst. R", aliases: ["abstain_recall"], unit: "ratio", better: "higher", note: "Of the unanswerable questions, how many it refused." },
  { key: "false_abstention_rate", group: "answers", label: "False abstention rate", short: "False abst.", aliases: [], unit: "ratio", better: "lower", note: "Answerable questions it refused anyway." },
  { key: "p50", group: "latency_ms", label: "Latency p50", short: "p50", aliases: ["p50_ms", "median"], unit: "ms", better: "lower", note: "Median retrieval latency." },
  { key: "p95", group: "latency_ms", label: "Latency p95", short: "p95", aliases: ["p95_ms"], unit: "ms", better: "lower", note: "95th percentile retrieval latency." },
];

export function metricDef(key: string): MetricDef | undefined {
  return METRICS.find((m) => m.key === key);
}

export function readMetric(cfg: EvalConfigResult | undefined, def: MetricDef): Metric | null {
  if (!cfg) return null;
  if (def.group === "answers") {
    const a = cfg.answers;
    if (!a) return null;
    // Abstention precision and recall live in a nested block with their own interval fields.
    if (def.key === "abstention_precision" || def.key === "abstention_recall" || def.key === "false_abstention_rate") {
      const ab = a.abstention;
      if (!ab) return null;
      // "false_abstention_rate" is already the field name; only precision and recall carry the prefix.
      const field = (def.key === "false_abstention_rate" ? def.key : def.key.replace("abstention_", "")) as "precision" | "recall" | "false_abstention_rate";
      const value = ab[field];
      if (typeof value !== "number") return null;
      const ci = field === "precision" ? ab.precision_ci : field === "recall" ? ab.recall_ci : null;
      return { value, lo: ci?.[0] ?? null, hi: ci?.[1] ?? null };
    }
    return metric(a[def.key] as MetricWire);
  }
  const bag = cfg[def.group] as Record<string, MetricWire> | undefined;
  if (!bag) return null;
  for (const k of [def.key, ...def.aliases]) {
    const m = metric(bag[k]);
    if (m) return m;
  }
  return null;
}

/** The paired comparison of `b` against `a` on a metric, flipped if the run stored it the other way round. */
export function comparison(run: EvalRun, metricKey: string, a: RetrievalConfig, b: RetrievalConfig): EvalComparison | null {
  for (const c of run.comparisons ?? []) {
    if (c.metric !== metricKey) continue;
    if (c.a === a && c.b === b) return c;
    if (c.a === b && c.b === a) {
      return {
        ...c,
        a,
        b,
        diff: c.diff == null ? null : -c.diff,
        ci_low: c.ci_high == null ? null : -c.ci_high,
        ci_high: c.ci_low == null ? null : -c.ci_low,
      };
    }
  }
  return null;
}

/** A run that must be presented as sample data: the harness's offline demo, or a web placeholder fixture. */
export function isSampleRun(run: Pick<EvalRun, "fake" | "_placeholder">): boolean {
  return run.fake === true || run._placeholder === true;
}

/** Configs present in a run, in pipeline order (dense baseline first, the full pipeline last). */
export function runConfigs(run: EvalRun): RetrievalConfig[] {
  return RETRIEVAL_CONFIGS.filter((c) => run.configs[c] != null);
}

/** The headline before/after path. BM25 is a side arm, not a step on the way. */
export const HEADLINE_PATH: RetrievalConfig[] = ["dense", "hybrid", "hybrid_rerank"];

export const CONFIG_LABEL: Record<RetrievalConfig, string> = {
  dense: "Dense",
  bm25: "BM25",
  hybrid: "Hybrid",
  hybrid_rerank: "Hybrid + rerank",
};

export const CONFIG_BLURB: Record<RetrievalConfig, string> = {
  dense: "Embedding search only. The baseline.",
  bm25: "Lexical search only.",
  hybrid: "Both arms, fused by reciprocal rank.",
  hybrid_rerank: "Fused, then re-scored by a cross-encoder.",
};

/** Best (lowest) rank at which any gold passage was retrieved; null when none was. */
export function bestGoldRank(ranks: (number | null)[] | undefined): number | null {
  if (!ranks) return null;
  let best: number | null = null;
  for (const r of ranks) if (r != null && (best == null || r < best)) best = r;
  return best;
}

export interface CalibrationPoint {
  threshold: number;
  precision: number | null;
  recall: number | null;
  falseAbstention: number | null;
}

export interface Calibration {
  chosen: number | null;
  points: CalibrationPoint[];
}

/** The abstention threshold sweep saved in the run (`calibration.curve`). */
export function readCalibration(run: EvalRun): Calibration | null {
  const cal = run.calibration;
  if (!cal?.curve?.length) return null;
  const points = cal.curve
    .filter((p) => typeof p.threshold === "number" && Number.isFinite(p.threshold))
    .map((p) => ({
      threshold: p.threshold,
      precision: num(p.precision),
      recall: num(p.recall),
      falseAbstention: num(p.false_abstention_rate),
    }))
    .sort((a, b) => a.threshold - b.threshold);
  return points.length ? { chosen: num(cal.abstain_threshold), points } : null;
}

/* ---------- corpus stats ---------- */

export interface Bucket {
  key: string;
  count: number;
}

export interface HistogramBin {
  from: number;
  to: number;
  count: number;
}

export interface CorpusStats {
  documents: number | null;
  chunks: number | null;
  tokens: number | null;
  byType: Bucket[];
  byYear: Bucket[];
  byDepartment: Bucket[];
  tokenHistogram: HistogramBin[];
  generatedAt: string | null;
  /** Issue date of the newest document in the record (`issued_range.max`). */
  cutoff: string | null;
  earliest: string | null;
  /** When the crawl last fetched a document (`last_fetched_at`). */
  crawledAt: string | null;
  /** What the ingest knows it left out (`coverage_gaps`, `crawl.excluded_by_reason`). Null when not reported. */
  gaps: CoverageGaps | null;
}

export interface CoverageGaps {
  annexPdfs: number | null;
  documentsWithAnnexPdfs: number | null;
  images: number | null;
  documentsWithImages: number | null;
  excluded: Bucket[];
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function str(v: unknown): string | null {
  return typeof v === "string" && v ? v : null;
}

function obj(v: unknown): Record<string, unknown> | null {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

function pick(obj: Record<string, unknown>, ...keys: string[]): unknown {
  for (const k of keys) if (obj[k] != null) return obj[k];
  return undefined;
}

function buckets(v: unknown): Bucket[] {
  if (!v) return [];
  if (Array.isArray(v)) {
    return (v as Record<string, unknown>[])
      .map((r) => ({
        key: String(pick(r, "key", "name", "label", "type", "source_type", "year", "department") ?? ""),
        count: num(pick(r, "count", "n", "documents", "value")) ?? 0,
      }))
      .filter((b) => b.key);
  }
  if (typeof v === "object") {
    return Object.entries(v as Record<string, unknown>)
      .map(([key, c]) => ({ key, count: num(c) ?? 0 }))
      .filter((b) => b.key);
  }
  return [];
}

function histogram(v: unknown): HistogramBin[] {
  if (!v) return [];
  if (Array.isArray(v)) {
    return (v as Record<string, unknown>[])
      .map((r) => ({
        from: num(pick(r, "from", "bin_start", "lo", "min", "start")) ?? 0,
        to: num(pick(r, "to", "bin_end", "hi", "max", "end")) ?? 0,
        count: num(pick(r, "count", "n")) ?? 0,
      }))
      .filter((b) => b.to > b.from);
  }
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    const edges = pick(o, "bins", "edges", "bin_edges");
    const counts = pick(o, "counts", "count");
    if (Array.isArray(edges) && Array.isArray(counts)) {
      return counts.map((c, i) => ({
        from: num(edges[i]) ?? 0,
        to: num(edges[i + 1]) ?? (num(edges[i]) ?? 0) + 1,
        count: num(c) ?? 0,
      }));
    }
    // {"0-100": 12, ...}
    return Object.entries(o)
      .map(([k, c]) => {
        const m = /^(\d+)\D+(\d+)$/.exec(k);
        return m ? { from: Number(m[1]), to: Number(m[2]), count: num(c) ?? 0 } : null;
      })
      .filter((b): b is HistogramBin => b != null);
  }
  return [];
}

export function normaliseCorpusStats(w: CorpusStatsWire): CorpusStats {
  const docs = pick(w, "documents", "n_documents", "document_count");
  const byType = buckets(pick(w, "documents_by_type", "by_type", "by_source_type"));
  const byYear = buckets(pick(w, "documents_by_year", "by_year")).sort((a, b) => a.key.localeCompare(b.key));
  const byDepartment = buckets(pick(w, "documents_by_department", "by_department")).sort((a, b) => b.count - a.count);
  const range = obj(pick(w, "issued_range"));
  const gapsWire = obj(pick(w, "coverage_gaps"));
  const excluded = buckets(obj(pick(w, "crawl"))?.excluded_by_reason).sort((a, b) => b.count - a.count);
  const docCount =
    num(docs) ??
    (docs && typeof docs === "object" ? num((docs as Record<string, unknown>).total) : null) ??
    (byType.length ? byType.reduce((s, b) => s + b.count, 0) : null);
  return {
    documents: docCount,
    chunks: num(pick(w, "chunks", "n_chunks", "chunk_count")),
    tokens: num(pick(w, "tokens", "total_tokens", "n_tokens")),
    byType: byType.sort((a, b) => b.count - a.count),
    byYear,
    byDepartment,
    tokenHistogram: histogram(pick(w, "token_histogram", "tokens_histogram", "chunk_token_histogram")),
    generatedAt: str(pick(w, "generated_at", "created_at", "built_at")),
    cutoff: str(range?.max) ?? str(pick(w, "cutoff", "latest_issued_on", "max_issued_on")),
    earliest: str(range?.min),
    crawledAt: str(pick(w, "last_fetched_at", "crawled_at")),
    gaps:
      gapsWire || excluded.length
        ? {
            annexPdfs: num(gapsWire?.annex_pdfs_not_ingested),
            documentsWithAnnexPdfs: num(gapsWire?.documents_with_annex_pdfs_not_ingested),
            images: num(gapsWire?.images_not_reproduced),
            documentsWithImages: num(gapsWire?.documents_with_formula_images),
            excluded,
          }
        : null,
  };
}
