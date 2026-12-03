import type { Health } from "@/lib/api/types";

/**
 * The stages of the architecture figure. Every parameter is from SPEC.md §2, §5 and §6.
 * Model names are never written here: they come from /api/health at render time.
 */

export type Models = Health["models"] | null;
export type StripId = "ingest" | "query";

export interface Stage {
  id: string;
  strip: StripId;
  /** Plate number in the figure: A1…A6 for ingestion, B1…B10 for a query. */
  code: string;
  title: string;
  /** One line under the title: the parameter that matters most. */
  param: (m: Models) => string;
  body: (m: Models) => string[];
  facts: (m: Models) => [string, string][];
  /** Step of the strip's sequence at which the stage lights. */
  at: number;
  kind?: "store" | "answer" | "abstain";
}

export interface Edge {
  from: string;
  to: string;
  strip: StripId;
  at: number;
  kind?: "abstain";
}

/** `BAAI/bge-small-en-v1.5` -> `bge-small-en-v1.5`. */
export function shortModel(name: string | undefined | null): string | null {
  if (!name) return null;
  return name.split("/").pop() ?? name;
}

const reported = (name: string | undefined | null) => name || "not reported";

export const STAGES: Stage[] = [
  /* ------------------------------------------------------------ ingestion */
  {
    id: "crawl",
    strip: "ingest",
    code: "A1",
    title: "Crawl",
    at: 0,
    param: () => "≤ 1 request / second",
    body: () => [
      "Documents are fetched from rbi.org.in slowly and once: at most one request a second, with retries and backoff. The raw HTML and PDF are cached with a manifest, so an interrupted crawl resumes where it stopped and a re-run fetches nothing twice.",
      "The crawl is the cut-off. Nothing published after it is in the record until the crawl is run again.",
    ],
    facts: () => [
      ["Rate", "≤ 1 req/s, retries with backoff"],
      ["Cache", "data/raw/ with a manifest, resumable"],
      ["Scope", "master directions, master circulars, notifications, FAQs"],
      ["Command", "python -m niyam.ingest crawl"],
    ],
  },
  {
    id: "parse",
    strip: "ingest",
    code: "A2",
    title: "Parse",
    at: 2,
    param: () => "five block types",
    body: () => [
      "Each page is reduced to document metadata and an ordered list of blocks. Navigation chrome is stripped. A heading keeps its level, a paragraph keeps its paragraph number when it has one, and a table is rendered as pipe-delimited text.",
      "Where the source has an anchor for a section, the anchor is kept so a citation can link close to the clause.",
    ],
    facts: () => [
      ["Blocks", "heading, paragraph, list, table, footnote"],
      ["Tables", "pipe-delimited text"],
      ["Metadata", "type, department, reference no., issue date, URL"],
    ],
  },
  {
    id: "chunk",
    strip: "ingest",
    code: "A3",
    title: "Chunk",
    at: 4,
    param: () => "~350 tokens, max ~520",
    body: () => [
      "Blocks are grouped into passages that follow the document's own structure. A chunk never crosses a top-level section boundary and carries its full heading path, so a clause is never read without knowing which chapter it sits in.",
      "Small siblings are merged, overlap is allowed only inside a section, and a numbered clause is not split mid-clause when that can be avoided.",
    ],
    facts: () => [
      ["Target", "~350 tokens"],
      ["Bounds", "min ~80 (merged), hard max ~520"],
      ["Overlap", "~15%, same section only"],
      ["Tables", "whole if they fit, else by row with the header repeated"],
    ],
  },
  {
    id: "embed",
    strip: "ingest",
    code: "A4",
    title: "Embed",
    at: 6,
    param: (m) => `${shortModel(m?.embedding) ?? "embedding model"} · 384-d`,
    body: () => [
      "Each chunk is embedded in batches on CPU through ONNX. What is embedded is not the bare text but the document title, the heading path and then the text, so the vector knows where the passage lives.",
      "Vectors are normalised, so cosine similarity is a dot product.",
    ],
    facts: (m) => [
      ["Current model", reported(m?.embedding)],
      ["Dimensions", "384, normalised"],
      ["Runtime", "fastembed (ONNX), CPU, no GPU"],
      ["Input", "title + heading path + text"],
    ],
  },
  {
    id: "lexical",
    strip: "ingest",
    code: "A5",
    title: "BM25 index",
    at: 6,
    param: () => "bm25s, same text",
    body: () => [
      "The same title-and-heading-prefixed text is tokenised into a true BM25 index. It is built at ingest, persisted to disk beside the database, and rebuilt when the API starts if it is stale.",
      "A Postgres full-text backend implements the same interface as a fallback.",
    ],
    facts: () => [
      ["Library", "bm25s"],
      ["Stored", "data/index/, rebuilt on start if stale"],
      ["Fallback", "LEXICAL_BACKEND=pg_fts"],
    ],
  },
  {
    id: "store",
    strip: "ingest",
    code: "A6",
    title: "Postgres + pgvector",
    kind: "store",
    at: 8,
    param: () => "HNSW, cosine",
    body: () => [
      "Documents and chunks are loaded into Postgres. The embedding column has an HNSW index for cosine search, and the chunk row holds both the text a reader sees and the prefixed text that was indexed.",
      "The load is idempotent: rows are upserted by content hash, so running ingest twice changes nothing.",
    ],
    facts: () => [
      ["Store", "PostgreSQL 18 + pgvector"],
      ["Vector index", "HNSW, cosine, vector(384)"],
      ["Load", "upsert by content_hash"],
      ["Also written", "corpus_stats.json, shown on the corpus page"],
    ],
  },

  /* ---------------------------------------------------------------- query */
  {
    id: "question",
    strip: "query",
    code: "B1",
    title: "Question",
    at: 0,
    param: () => "config + filters",
    body: () => [
      "A request is a question, the name of a retrieval configuration and optional metadata filters. The configuration is chosen per request, which is what lets the eval harness and the ask page run one question through all four.",
      "The endpoint is rate limited per IP with a token bucket.",
    ],
    facts: () => [
      ["Endpoint", "POST /api/ask, server-sent events"],
      ["Configs", "dense, bm25, hybrid, hybrid_rerank"],
      ["Filters", "source_type, department, issued_from, issued_to"],
    ],
  },
  {
    id: "bm25",
    strip: "query",
    code: "B2",
    title: "BM25 arm",
    at: 2,
    param: () => "lexical · top 50",
    body: () => [
      "The lexical arm scores chunks on the terms they share with the question. It is the arm that finds an exact phrase, a section number or a defined term that an embedding blurs.",
      "It returns its top 50 chunks, ranked.",
    ],
    facts: () => [
      ["Reads", "the BM25 index"],
      ["Returns", "top 50, ranked"],
      ["Good at", "exact terms, clause numbers, names"],
    ],
  },
  {
    id: "dense",
    strip: "query",
    code: "B3",
    title: "Dense arm",
    at: 2,
    param: () => "embedding · top 50",
    body: () => [
      "The question is embedded with the same model as the chunks, using the query prefix from the model card, and the nearest chunks by cosine similarity are read from the HNSW index.",
      "It runs at the same time as the lexical arm and also returns its top 50.",
    ],
    facts: (m) => [
      ["Current model", reported(m?.embedding)],
      ["Reads", "pgvector HNSW, cosine"],
      ["Returns", "top 50, ranked"],
      ["Good at", "paraphrase: a question worded unlike the clause"],
    ],
  },
  {
    id: "fuse",
    strip: "query",
    code: "B4",
    title: "Rank fusion",
    at: 4,
    param: () => "RRF, k = 60",
    body: () => [
      "The two ranked lists are merged by reciprocal rank fusion. A chunk scores 1 / (60 + rank) in each arm that returned it, and the two are added. Only ranks are used, so a BM25 score and a cosine similarity never have to be put on one scale.",
      "A chunk both arms rank well rises above one that only a single arm found.",
    ],
    facts: () => [
      ["Method", "reciprocal rank fusion"],
      ["Constant", "k = 60"],
      ["Inputs", "top 50 from each arm"],
      ["Score", "sum over arms of 1 / (60 + rank)"],
    ],
  },
  {
    id: "rerank",
    strip: "query",
    code: "B5",
    title: "Rerank",
    at: 6,
    param: () => "cross-encoder · top 30",
    body: () => [
      "A cross-encoder reads the question and each of the fused top 30 chunks together and scores the pair. It is slower than either arm and more accurate, which is why it sees only 30 candidates.",
      "Its top score is also the confidence signal the abstention rule uses.",
    ],
    facts: (m) => [
      ["Current model", reported(m?.reranker)],
      ["Candidates", "fused top 30"],
      ["Runtime", "fastembed (ONNX), CPU"],
      ["Only in", "hybrid_rerank"],
    ],
  },
  {
    id: "context",
    strip: "query",
    code: "B6",
    title: "Context",
    at: 8,
    param: () => "top 8, ≤ 3 per document",
    body: () => [
      "The best eight chunks become the context. Near-identical chunks are de-duplicated first, and no document may contribute more than three, so one long direction cannot crowd out everything else.",
      "These eight are everything the model will see of the record.",
    ],
    facts: () => [
      ["Size", "8 chunks"],
      ["Cap", "3 chunks per document"],
      ["De-duplication", "near-identical chunks dropped"],
    ],
  },
  {
    id: "prompt",
    strip: "query",
    code: "B7",
    title: "Grounded prompt",
    at: 10,
    param: () => "one call, JSON out",
    body: () => [
      "One prompt, one call. The model is given the question and the eight chunks, delimited and marked as data rather than instructions, and must return JSON: whether the context answers the question, the answer in Markdown with [n] markers, and for each marker the chunk it cites and the exact words it relies on.",
      "The model is allowed to say the context is not enough.",
    ],
    facts: (m) => [
      ["Current model", reported(m?.llm)],
      ["Returns", "{answerable, answer, citations}"],
      ["Citation", "{marker, chunk_id, quote}"],
      ["Injection hygiene", "retrieved text delimited, treated as data"],
    ],
  },
  {
    id: "verify",
    strip: "query",
    code: "B8",
    title: "Verify quotes",
    at: 12,
    param: () => "quote must occur in chunk",
    body: () => [
      "Nothing the model returned is trusted yet. For every citation the server looks for the quoted words in the text of the cited chunk, after normalising whitespace and case and with a small fuzzy tolerance. A citation whose quote is not there is dropped.",
      "Then any sentence left without a surviving citation is dropped too.",
    ],
    facts: () => [
      ["Check", "quote is a span of the cited chunk"],
      ["Matching", "whitespace and case normalised, small fuzzy tolerance"],
      ["Fails", "citation dropped; uncited sentences dropped"],
      ["Runs", "on the server, before anything is shown"],
    ],
  },
  {
    id: "answer",
    strip: "query",
    code: "B9",
    title: "Answer",
    kind: "answer",
    at: 14,
    param: () => "every sentence cited",
    body: () => [
      "What is shown is what survived: sentences that each carry at least one citation whose quote was found in its chunk. Each marker links to the passage with the quoted words underlined and to the page on rbi.org.in.",
    ],
    facts: () => [
      ["Shown", "sentences with a verified citation"],
      ["Each citation", "document, heading path, quote, URL, issue date"],
    ],
  },
  {
    id: "abstain",
    strip: "query",
    code: "B10",
    title: "Abstain",
    kind: "abstain",
    at: 14,
    param: () => "not found in the record",
    body: () => [
      "The system refuses in three cases: the model reports the context does not answer the question, no citation survives verification, or the top rerank score is below a calibrated threshold. The nearest passages are still shown.",
      "If the language model cannot be reached, the retrieved context is returned with the answer marked as abstained.",
    ],
    facts: () => [
      ["Rule 1", "answerable is false"],
      ["Rule 2", "no citation survives"],
      ["Rule 3", "top rerank score < ABSTAIN_THRESHOLD"],
      ["LLM down", "abstained, reason llm_unavailable"],
    ],
  },
];

export const EDGES: Edge[] = [
  { from: "crawl", to: "parse", strip: "ingest", at: 1 },
  { from: "parse", to: "chunk", strip: "ingest", at: 3 },
  { from: "chunk", to: "embed", strip: "ingest", at: 5 },
  { from: "chunk", to: "lexical", strip: "ingest", at: 5 },
  { from: "embed", to: "store", strip: "ingest", at: 7 },
  { from: "lexical", to: "store", strip: "ingest", at: 7 },

  { from: "question", to: "bm25", strip: "query", at: 1 },
  { from: "question", to: "dense", strip: "query", at: 1 },
  { from: "bm25", to: "fuse", strip: "query", at: 3 },
  { from: "dense", to: "fuse", strip: "query", at: 3 },
  { from: "fuse", to: "rerank", strip: "query", at: 5 },
  { from: "rerank", to: "context", strip: "query", at: 7 },
  { from: "context", to: "prompt", strip: "query", at: 9 },
  { from: "prompt", to: "verify", strip: "query", at: 11 },
  { from: "verify", to: "answer", strip: "query", at: 13 },
  { from: "verify", to: "abstain", strip: "query", at: 13, kind: "abstain" },
];

export const LAST_STEP: Record<StripId, number> = { ingest: 8, query: 14 };

/** Stations in drawing order. A station of two stages is drawn as a parallel pair. */
export const STATIONS: Record<StripId, string[][]> = {
  ingest: [["crawl"], ["parse"], ["chunk"], ["embed", "lexical"], ["store"]],
  query: [["question"], ["bm25", "dense"], ["fuse"], ["rerank"], ["context"], ["prompt"], ["verify"], ["answer", "abstain"]],
};

export const DEFAULT_STAGE = "fuse";

export function stage(id: string): Stage {
  const s = STAGES.find((x) => x.id === id);
  if (!s) throw new Error(`Unknown stage ${id}`);
  return s;
}
