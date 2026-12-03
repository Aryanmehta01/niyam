/**
 * Wire types for the Niyam API, written by hand from SPEC.md §6 (HTTP/SSE) and §7 (eval run JSON).
 * JSON is snake_case on the wire and is kept that way here: no mapping layer to drift.
 *
 * Where the spec leaves a shape open (corpus stats, metric values, the calibration curve),
 * the type is deliberately permissive and `normalise.ts` turns it into one strict shape for the UI.
 */

export const RETRIEVAL_CONFIGS = ["dense", "bm25", "hybrid", "hybrid_rerank"] as const;
export type RetrievalConfig = (typeof RETRIEVAL_CONFIGS)[number];

export const STAGE_NAMES = ["bm25", "dense", "fused", "reranked"] as const;
export type StageName = (typeof STAGE_NAMES)[number];

export type SourceType = "master_direction" | "master_circular" | "notification" | "faq";

export interface Filters {
  source_type?: SourceType;
  department?: string;
  issued_from?: string;
  issued_to?: string;
  /** A value (or values) from GET /api/entities. Documents with no entity always pass. */
  entity?: string | string[];
}

/* ---------- retrieval ---------- */

export interface HitLite {
  chunk_id: number;
  document_id: string;
  title: string;
  heading_path: string[];
  score: number;
  rank: number;
}

export interface Hit extends HitLite {
  source_type: SourceType | string;
  department: string | null;
  issued_on: string | null;
  url: string;
  text: string;
  ranks: Partial<Record<StageName, number>>;
  entity?: string | null;
  superseded_by?: string | null;
}

export interface SearchRequest {
  question: string;
  config?: RetrievalConfig;
  top_k?: number;
  filters?: Filters;
}

export interface SearchResponse {
  config: RetrievalConfig;
  stages: Partial<Record<StageName, Hit[]>>;
  results: Hit[];
  timings_ms: Partial<Timings>;
}

/* ---------- answers ---------- */

export interface Citation {
  marker: number;
  chunk_id: number;
  document_id: string;
  title: string;
  heading_path: string[];
  quote: string;
  url: string;
  issued_on: string | null;
}

export interface Timings {
  bm25: number;
  dense: number;
  fuse: number;
  rerank: number;
  generate: number;
  total: number;
}

export interface Answer {
  question: string;
  config: RetrievalConfig;
  abstained: boolean;
  /** One of ABSTAIN_REASONS; typed as string so an unknown future value still renders. */
  abstain_reason?: string | null;
  answer_markdown: string;
  citations: Citation[];
  context_chunk_ids: number[];
  timings_ms: Partial<Timings>;
  model: string;
  usage: { input_tokens: number; output_tokens: number };
}

export const ABSTAIN_REASONS = [
  "no_results",
  "low_retrieval_confidence",
  "not_answerable",
  "no_verified_citations",
  "llm_unavailable",
  "model_output_invalid",
] as const;

export interface AskRequest {
  question: string;
  config?: RetrievalConfig;
  filters?: Filters;
  include_superseded?: boolean;
}

/** The SSE events of `POST /api/ask`, in the order the server sends them. */
export type AskEvent =
  | { event: "stage"; data: { name: StageName; hits: HitLite[]; ms: number } }
  | { event: "context"; data: { chunks: Hit[] } }
  | { event: "token"; data: { text: string } }
  | { event: "final"; data: Answer }
  | { event: "error"; data: { message: string } };

/* ---------- corpus ---------- */

export interface Health {
  status: string;
  version: string;
  documents: number;
  chunks: number;
  models: { embedding: string; reranker: string; llm: string };
  index_built_at: string | null;
  /** `source` is "fallback" until an eval run has calibrated the value. */
  abstain_threshold?: { value?: number | null; source?: string | null } | null;
}

export interface DocumentMeta {
  id: string;
  source_type: SourceType | string;
  rbi_id?: string | null;
  title: string;
  department?: string | null;
  reference_no?: string | null;
  issued_on?: string | null;
  url: string;
  pdf_url?: string | null;
  n_chunks?: number;
  fetched_at?: string | null;
  /** The kind of regulated entity the document is addressed to; null when it is not entity-specific. */
  entity?: string | null;
  /** Id of the newer document that replaces this one, with how that was established. */
  superseded_by?: string | null;
  superseded_source?: string | null;
  superseded_evidence?: string | null;
}

export interface EntityList {
  items: { entity: string; documents: number }[];
  without_entity: number;
}

export interface DocumentList {
  total: number;
  items: DocumentMeta[];
}

export interface DocumentChunk {
  id: number;
  ordinal: number;
  heading_path: string[];
  text: string;
}

export interface DocumentDetail extends DocumentMeta {
  chunks: DocumentChunk[];
}

/** `prev` / `next` as the API returns them: `{id, ordinal, heading_path, text}` or null. A bare string is tolerated. */
export type NeighbourText = string | { id?: number; ordinal?: number; heading_path?: string[]; text: string } | null | undefined;

export interface ChunkDetail {
  id: number;
  document_id: string;
  ordinal: number;
  heading_path: string[];
  section_no?: string | null;
  text: string;
  document: DocumentMeta;
  prev?: NeighbourText;
  next?: NeighbourText;
}

/**
 * `corpus_stats.json`. SPEC §5 names the contents ("documents by type/year/department,
 * chunk count, token histogram") but not the keys, so everything is optional and
 * `normaliseCorpusStats` accepts the obvious spellings.
 */
export type CorpusStatsWire = Record<string, unknown>;

/* ---------- evals (SPEC §7 + evals/README.md "Run JSON") ---------- */

/** A metric with its bootstrap interval. `value` is null when there was no data. Bare numbers are tolerated. */
export type MetricWire =
  | number
  | null
  | {
      value?: number | null;
      mean?: number;
      ci?: [number, number];
      ci_low?: number | null;
      ci_high?: number | null;
      n?: number;
    };

export interface AbstentionWire {
  precision?: number | null;
  recall?: number | null;
  f1?: number | null;
  false_abstention_rate?: number | null;
  tp?: number;
  fp?: number;
  fn?: number;
  tn?: number;
  precision_ci?: [number, number] | null;
  recall_ci?: [number, number] | null;
  n_gated?: number;
}

export interface EvalAnswersWire {
  n?: number;
  faithfulness?: MetricWire;
  answer_correctness?: MetricWire;
  citation_precision?: MetricWire;
  abstention?: AbstentionWire;
  abstention_rate_answerable?: number | null;
  judged?: boolean | number;
  [key: string]: unknown;
}

export interface EvalConfigResult {
  retrieval: Record<string, MetricWire>;
  /** Present only for the configs answers were generated for (default: dense and hybrid_rerank). */
  answers?: EvalAnswersWire;
  latency_ms?: { p50?: number | null; p95?: number | null; n?: number };
}

export interface EvalRetrieved {
  chunk_id: number;
  document_id: string;
  rank: number;
  score?: number;
  relevant: boolean;
}

export interface EvalAnswerWire {
  abstained?: boolean;
  llm_abstained?: boolean;
  abstain_reason?: string | null;
  answer_markdown?: string;
  citations?: { marker: number | string; chunk_id: number; verified?: boolean; relevant?: boolean }[];
  context_chunk_ids?: number[];
  top_score?: number | null;
  model?: string;
  correctness?: unknown;
}

export interface EvalQuestionConfig {
  /** Rank at which each gold passage was found (1-based), null when it was not found in the top 10. */
  ranks_of_gold: (number | null)[];
  recall_at_5?: number;
  /** Reciprocal rank at 10. */
  rr?: number;
  metrics?: Record<string, number | null>;
  top_score?: number | null;
  latency_ms?: number | null;
  retrieved: EvalRetrieved[];
  abstained?: boolean | null;
  faithfulness?: number | null;
  /** An object in real runs; SPEC §7 originally allowed a bare string. */
  answer?: EvalAnswerWire | string | null;
}

export type QuestionType =
  | "factual"
  | "numeric"
  | "procedural"
  | "definition"
  | "multi_passage"
  | "unanswerable";

export interface EvalQuestion {
  id: string;
  type: QuestionType | string;
  question: string;
  per_config: Partial<Record<RetrievalConfig, EvalQuestionConfig>>;
}

/** Paired bootstrap of mean(b - a) over questions: the evidence that one config beats another. */
export interface EvalComparison {
  metric: string;
  a: RetrievalConfig;
  b: RetrievalConfig;
  diff: number | null;
  ci_low: number | null;
  ci_high: number | null;
  p_value: number | null;
  n?: number;
  significant: boolean;
}

export interface CalibrationCurvePoint {
  threshold: number;
  precision?: number | null;
  recall?: number | null;
  false_abstention_rate?: number | null;
  [key: string]: unknown;
}

export interface EvalCalibration {
  abstain_threshold?: number | null;
  rule?: unknown;
  in_sample?: Record<string, unknown> | null;
  cross_validated?: Record<string, unknown> | null;
  curve?: CalibrationCurvePoint[];
}

export interface EvalRun {
  schema_version?: number | string;
  id: string;
  created_at: string;
  label: string;
  /** True for the offline demo on a fictional corpus. Such a run is sample data, never a result. */
  fake?: boolean;
  status?: "complete" | "partial";
  status_reason?: string | null;
  git_sha?: string;
  corpus?: { documents: number; chunks: number };
  models?: Record<string, string>;
  golden?: { version: string; n: number; n_answerable?: number; by_type: Record<string, number> };
  settings?: Record<string, unknown>;
  mode?: "retrieval_only" | "answers";
  answers_skipped_reason?: string | null;
  judge_skipped_reason?: string | null;
  configs: Partial<Record<RetrievalConfig, EvalConfigResult>>;
  comparisons?: EvalComparison[];
  calibration?: EvalCalibration | null;
  judge_usage?: { calls?: number; cache_hits?: number; retries?: number; input_tokens?: number; output_tokens?: number };
  per_question: EvalQuestion[];
  /** Set by the placeholder fixtures in public/samples only. */
  _placeholder?: boolean;
}

export interface EvalRunSummary {
  id: string;
  created_at: string;
  label: string;
  n_questions: number;
  configs: RetrievalConfig[];
  fake?: boolean;
  headline?: boolean;
}

/* ---------- sample-data mode ---------- */

/** One recorded `/api/ask` stream: the SSE events with their offset from the request start. */
export interface AskRecording {
  _placeholder?: boolean;
  _note?: string;
  question: string;
  config: RetrievalConfig;
  events: (AskEvent & { t_ms: number })[];
}

export interface AskRecordingIndex {
  _placeholder?: boolean;
  _note?: string;
  questions: { slug: string; question: string; configs: RetrievalConfig[]; abstains?: boolean }[];
}
