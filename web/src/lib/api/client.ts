import { readSse } from "./sse";
import type {
  AskEvent,
  AskRecording,
  AskRecordingIndex,
  AskRequest,
  ChunkDetail,
  CorpusStatsWire,
  DocumentDetail,
  DocumentList,
  EntityList,
  EvalRun,
  EvalRunSummary,
  Health,
  SearchRequest,
  SearchResponse,
} from "./types";

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000").replace(/\/+$/, "");

export type ApiMode = "live" | "sample";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Sample mode has no recording for the question that was asked. Not a failure: the UI lists what it has. */
export class NoRecordingError extends Error {
  constructor(readonly available: AskRecordingIndex["questions"]) {
    super("No recording for this question in sample-data mode.");
    this.name = "NoRecordingError";
  }
}

export interface DocumentQuery {
  query?: string;
  source_type?: string;
  limit?: number;
  offset?: number;
}

export interface Api {
  mode: ApiMode;
  health(signal?: AbortSignal): Promise<Health>;
  corpusStats(signal?: AbortSignal): Promise<CorpusStatsWire>;
  documents(q?: DocumentQuery, signal?: AbortSignal): Promise<DocumentList>;
  document(id: string, signal?: AbortSignal): Promise<DocumentDetail>;
  chunk(id: number, signal?: AbortSignal): Promise<ChunkDetail>;
  search(req: SearchRequest, signal?: AbortSignal): Promise<SearchResponse>;
  ask(req: AskRequest, signal?: AbortSignal): AsyncGenerator<AskEvent, void, void>;
  evalRuns(signal?: AbortSignal): Promise<EvalRunSummary[]>;
  evalRun(id: string, signal?: AbortSignal): Promise<EvalRun>;
  evalLatest(signal?: AbortSignal): Promise<EvalRun>;
  /** Entity types a question can be narrowed to. Empty in sample mode. */
  entities(signal?: AbortSignal): Promise<EntityList>;
  /** Questions that can be replayed. Empty in live mode. */
  recordedQuestions(signal?: AbortSignal): Promise<AskRecordingIndex["questions"]>;
}

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { ...init, headers: { Accept: "application/json", ...init?.headers } });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError(`Could not reach ${url}`);
  }
  if (!res.ok) {
    let detail = "";
    try {
      const body = (await res.json()) as { detail?: unknown; message?: unknown };
      const d = body.detail ?? body.message;
      if (typeof d === "string") detail = `: ${d}`;
    } catch {
      /* not JSON */
    }
    throw new ApiError(`${res.status} ${res.statusText}${detail}`, res.status);
  }
  return (await res.json()) as T;
}

/* ------------------------------------------------------------------ live */

export function liveApi(base: string = API_BASE): Api {
  const u = (path: string) => `${base}/api${path}`;
  return {
    mode: "live",
    health: (signal) => getJson<Health>(u("/health"), { signal }),
    corpusStats: (signal) => getJson<CorpusStatsWire>(u("/corpus/stats"), { signal }),
    documents: (q = {}, signal) => {
      const p = new URLSearchParams();
      if (q.query) p.set("query", q.query);
      if (q.source_type) p.set("source_type", q.source_type);
      if (q.limit != null) p.set("limit", String(q.limit));
      if (q.offset != null) p.set("offset", String(q.offset));
      const qs = p.toString();
      return getJson<DocumentList>(u(`/documents${qs ? `?${qs}` : ""}`), { signal });
    },
    document: (id, signal) => getJson<DocumentDetail>(u(`/documents/${encodeURIComponent(id)}`), { signal }),
    chunk: (id, signal) => getJson<ChunkDetail>(u(`/chunks/${id}`), { signal }),
    search: (req, signal) =>
      getJson<SearchResponse>(u("/search"), {
        method: "POST",
        body: JSON.stringify(req),
        headers: { "Content-Type": "application/json" },
        signal,
      }),
    async *ask(req, signal) {
      let res: Response;
      try {
        res = await fetch(u("/ask"), {
          method: "POST",
          body: JSON.stringify(req),
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          signal,
        });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        throw new ApiError("Could not reach the API.");
      }
      if (res.status === 429) throw new ApiError("Rate limit reached. Wait a moment and ask again.", 429);
      if (!res.ok || !res.body) throw new ApiError(`${res.status} ${res.statusText}`, res.status);
      yield* readSse(res.body, signal);
    },
    evalRuns: (signal) => getJson<EvalRunSummary[]>(u("/evals/runs"), { signal }),
    evalRun: (id, signal) => getJson<EvalRun>(u(`/evals/runs/${encodeURIComponent(id)}`), { signal }),
    evalLatest: (signal) => getJson<EvalRun>(u("/evals/latest"), { signal }),
    entities: (signal) => getJson<EntityList>(u("/entities"), { signal }),
    recordedQuestions: async () => [],
  };
}

/* ---------------------------------------------------------------- sample */

export function normaliseQuestion(q: string): string {
  return q
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException("Aborted", "AbortError"));
    const t = setTimeout(resolve, ms);
    signal?.addEventListener(
      "abort",
      () => {
        clearTimeout(t);
        reject(new DOMException("Aborted", "AbortError"));
      },
      { once: true },
    );
  });
}

/**
 * Replays the files under `public/samples/`. Same interface as the live client, same shapes,
 * and the recorded SSE stream is replayed with its recorded timing.
 */
export function sampleApi(root = "/samples"): Api {
  const s = (path: string) => `${root}${path}`;
  const index = (signal?: AbortSignal) => getJson<AskRecordingIndex>(s("/ask/index.json"), { signal });
  return {
    mode: "sample",
    health: (signal) => getJson<Health>(s("/health.json"), { signal }),
    corpusStats: (signal) => getJson<CorpusStatsWire>(s("/corpus_stats.json"), { signal }),
    async documents(q = {}, signal) {
      const all = await getJson<DocumentList>(s("/documents.json"), { signal });
      const needle = q.query?.trim().toLowerCase();
      let items = all.items;
      if (q.source_type) items = items.filter((d) => d.source_type === q.source_type);
      if (needle)
        items = items.filter((d) =>
          [d.title, d.department, d.reference_no, d.id].some((f) => f?.toLowerCase().includes(needle)),
        );
      const offset = q.offset ?? 0;
      return { total: items.length, items: items.slice(offset, offset + (q.limit ?? 50)) };
    },
    document: (id, signal) => getJson<DocumentDetail>(s(`/documents/${encodeURIComponent(id)}.json`), { signal }),
    chunk: (id, signal) => getJson<ChunkDetail>(s(`/chunks/${id}.json`), { signal }),
    search: async () => {
      throw new ApiError("Search is not recorded in sample-data mode.");
    },
    async *ask(req, signal) {
      const idx = await index(signal);
      const want = normaliseQuestion(req.question);
      const entry = idx.questions.find((q) => normaliseQuestion(q.question) === want);
      if (!entry) throw new NoRecordingError(idx.questions);
      const config = req.config && entry.configs.includes(req.config) ? req.config : entry.configs[0];
      const rec = await getJson<AskRecording>(s(`/ask/${entry.slug}.${config}.json`), { signal });
      let clock = 0;
      for (const { t_ms, ...ev } of rec.events) {
        await sleep(Math.max(0, t_ms - clock), signal);
        clock = t_ms;
        yield ev as AskEvent;
      }
    },
    evalRuns: (signal) => getJson<EvalRunSummary[]>(s("/evals/runs.json"), { signal }),
    evalRun: (id, signal) => getJson<EvalRun>(s(`/evals/runs/${encodeURIComponent(id)}.json`), { signal }),
    evalLatest: (signal) => getJson<EvalRun>(s("/evals/latest.json"), { signal }),
    entities: async () => ({ items: [], without_entity: 0 }),
    recordedQuestions: async (signal) => (await index(signal)).questions,
  };
}

/** One cheap health probe decides the mode for the session. */
export async function probe(base: string = API_BASE, timeoutMs = 2500): Promise<Health | null> {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}/api/health`, { signal: ctl.signal, headers: { Accept: "application/json" } });
    if (!res.ok) return null;
    return (await res.json()) as Health;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
