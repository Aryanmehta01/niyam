# Niyam — build spec (the contract; read fully before writing code)

**Niyam** (नियम, "rule") is a question-answering system over Reserve Bank of India regulations. It answers with clickable, verified citations, says "not found" when the corpus does not support an answer, and ships with an evaluation harness and dashboard that show, with real measured numbers, how much each retrieval improvement helped (dense baseline → hybrid → hybrid + reranker).

Owner: Aryan Mehta (software engineer, evaluation engineering for LLM agents). This is a portfolio flagship: it must be production-grade, deployment-ready, and its numbers must be real. **Never fabricate a metric, a document count, or a benchmark result anywhere (code, README, UI fixtures labelled as real).** Demo fixtures are allowed only if visibly labelled as sample data.

## 1. Non-negotiables
- Every answer sentence that states a fact carries a citation to a retrieved chunk; every citation is **verified** server-side (the quoted span must actually occur in the cited chunk) before it is shown.
- The system abstains ("Not found in the indexed RBI documents") when retrieval confidence is low or the model reports the context is insufficient. Abstention is evaluated, not assumed.
- Retrieval configurations are first-class and switchable per request, so the eval harness and the UI can run the same question through `dense`, `bm25`, `hybrid`, `hybrid_rerank`.
- Reproducible: one command to ingest, one to evaluate, one to run. Pinned dependencies, a lockfile, seeded sampling.
- No secrets in the repo. `.env` is gitignored; `.env.example` documents every variable.
- Tests exist and pass for chunking, fusion, metrics, citation verification, and the API contract.

## 2. Environment and stack
- Dev machine: macOS arm64, 8 GB RAM, limited disk. Keep models small and memory flat; never load torch. No GPU.
- Python 3.12, managed with **uv** (`backend/pyproject.toml`, `uv.lock`). FastAPI + uvicorn, psycopg 3 (async pool), pydantic v2 / pydantic-settings, structlog, httpx, tenacity.
- PostgreSQL 18 + **pgvector** (HNSW, cosine). Local dev DB: `postgresql://localhost:5432/niyam`.
- Embeddings: **fastembed** (ONNX, CPU) `BAAI/bge-small-en-v1.5`, 384 dimensions, normalised. Query prefix per the model card.
- Lexical: true **BM25** via `bm25s` over the chunks table (built at ingest, persisted under `data/index/`, rebuilt on API start if stale). A Postgres full-text fallback (`LEXICAL_BACKEND=pg_fts`) implements the same interface.
- Reranker: fastembed `TextCrossEncoder` with a small cross-encoder (default `Xenova/ms-marco-MiniLM-L-6-v2`; the retrieval owner may pick a better fastembed-supported model if it fits in ~500 MB RAM and measurably wins on the golden set).
- Generation and judging: **Google Gemini** through the `google-genai` SDK (free tier; key in `GEMINI_API_KEY`). The provider sits behind an `LLM` protocol with at least `gemini` and `anthropic` implementations plus a deterministic `fake` for tests. **Look up the current SDK usage and current model ids in the official docs before coding; do not rely on memory.** Free-tier rate limits are real: every LLM call goes through one rate limiter with retry/backoff and an on-disk response cache keyed by (model, prompt hash) used by the eval harness.
- Evaluation: retrieval metrics implemented in-house (tested); faithfulness via **Ragas** with the Gemini judge.
- Frontend: Next.js (App Router) + TypeScript, in `web/`. See §8.
- Containers: `backend/Dockerfile`, `web/Dockerfile`, `docker-compose.yml` (db with pgvector, api, web). CI in GitHub Actions.

## 3. Repository layout and ownership
```
niyam/
  SPEC.md  README.md  Makefile  docker-compose.yml  .env.example
  backend/
    pyproject.toml  uv.lock  Dockerfile
    niyam/
      config.py            # shared: settings (manager-owned)
      db/                  # shared: schema.sql, pool.py, migrate.py (manager-owned)
      types.py             # shared: dataclasses used across packages (manager-owned)
      ingest/              # INGEST owner
      retrieval/           # RETRIEVAL+API owner
      generation/          # RETRIEVAL+API owner
      api/                 # RETRIEVAL+API owner
      evals/               # EVALS owner
    tests/                 # each owner adds tests/test_<area>_*.py
  evals/golden/            # golden set (jsonl), EVALS owner
  evals/runs/              # committed result JSON, EVALS owner
  data/                    # gitignored except data/README.md
  web/                     # FRONTEND owner
  deploy/  .github/        # INFRA owner
```
**Edit only what you own.** If you need a change in shared files, say so in your report; do not edit them.

## 4. Data model (`backend/niyam/db/schema.sql` is the source of truth)
- `documents`: `id text pk` (stable slug, e.g. `md-12345`), `source_type` (`master_direction | master_circular | notification | faq`), `rbi_id text`, `title`, `department`, `reference_no`, `issued_on date`, `url`, `pdf_url`, `content_hash`, `n_chunks int`, `fetched_at`, `meta jsonb`.
- `chunks`: `id bigserial pk`, `document_id fk`, `ordinal int`, `heading_path text[]` (e.g. `{Chapter III, 12. KYC for individuals}`), `section_no text`, `text text` (what the user reads), `embed_text text` (heading path + text, what is embedded and BM25-indexed), `token_count int`, `char_start int`, `char_end int`, `embedding vector(384)`, `tsv tsvector` (generated), `meta jsonb`. HNSW index on `embedding`, GIN on `tsv`, unique `(document_id, ordinal)`.
- `query_log`: one row per `/api/ask` (question, config, per-stage latency ms, retrieved chunk ids with scores, abstained, model, token counts, answer hash). No IP addresses or personal data.

## 5. Ingestion (INGEST owner)
`uv run python -m niyam.ingest <crawl|parse|chunk|embed|load|all> [--limit N] [--since YYYY]`
- **Crawl** politely (≤ 1 req/s, retries with backoff, resumable, raw HTML/PDF cached under `data/raw/` with a manifest). The crawl algorithm and corpus scope come from the recon report (path given in your brief). Target roughly 1,000–1,500 current documents.
- **Parse** to a clean structured form: document metadata + an ordered list of blocks (`heading` with level, `paragraph` with its paragraph number if any, `list`, `table` rendered as pipe-delimited text, `footnote`). Strip navigation chrome. Keep the source URL anchor when one exists.
- **Heading-aware chunking**: chunks never cross a top-level section boundary; a chunk carries its full heading path; target ~350 tokens, hard max ~520, min ~80 (merge small siblings), ~15% overlap only inside the same section; tables are kept whole when they fit and split by row with the header repeated when they do not; numbered clauses are not split mid-clause when avoidable. `embed_text = " > ".join(heading_path) + "\n" + text`, prefixed with the document title.
- **Embed** in batches with fastembed; **load** idempotently (upsert by `content_hash`; re-running changes nothing). Build/persist the BM25 index.
- Emit `data/processed/corpus_stats.json` (documents by type/year/department, chunk count, token histogram) — the API serves it and the UI shows it.
- Tests: chunker invariants (no boundary crossing, size bounds, heading paths, table handling) on the saved sample HTML.

## 6. Retrieval, generation, API (RETRIEVAL+API owner)
Retrieval configs (exact names): `dense`, `bm25`, `hybrid` (reciprocal rank fusion, k=60, top 50 from each arm), `hybrid_rerank` (cross-encoder over the fused top 30). Default answer context: top 8 chunks, with de-duplication of near-identical chunks and a cap of 5 chunks per document (3 until eval v1 showed it pushed gold passages out of the context) and at most 2 near-identical provisions from sibling entity-specific documents (`CONTEXT_TWIN_CAP`). Documents marked `meta.superseded_by` are excluded unless `include_superseded` is set. Optional metadata filters: `source_type`, `department`, `issued_from`, `issued_to`, `entity`.

Generation: one grounded prompt; the model returns structured JSON `{answerable, answer, citations:[{marker, chunk_id, quote}]}` where `answer` is Markdown with `[1]`-style markers. Server then: (a) verifies each quote occurs in its chunk (normalised whitespace/case, small fuzzy tolerance), dropping unverifiable citations and any sentence left with none; (b) abstains if `answerable` is false, if no citation survives, or if the top rerank score is below a threshold `ABSTAIN_THRESHOLD` (the EVALS owner calibrates it; default from config). Prompt-injection hygiene: retrieved text is delimited and treated as data.

### HTTP contract (JSON, snake_case; all under `/api`)
- `GET /api/health` → `{status, version, documents, chunks, models:{embedding, reranker, llm}, index_built_at}`
- `GET /api/corpus/stats` → contents of `corpus_stats.json`
- `GET /api/documents?query=&source_type=&limit=&offset=` → `{total, items:[Document]}`
- `GET /api/documents/{id}` → `Document` + `chunks:[{id, ordinal, heading_path, text}]`
- `GET /api/chunks/{id}` → `Chunk` + `document` + `prev`/`next` chunk text (for the source viewer)
- `POST /api/search` body `{question, config?, top_k?, filters?}` → `{config, stages:{bm25?:[Hit], dense?:[Hit], fused?:[Hit], reranked?:[Hit]}, results:[Hit], timings_ms}`
- `POST /api/ask` body `{question, config?, filters?}` → **Server-Sent Events**, in order:
  - `event: stage` data `{name:"bm25"|"dense"|"fused"|"reranked", hits:[HitLite], ms}` (one per stage that ran)
  - `event: context` data `{chunks:[Hit]}` (what the model will see)
  - `event: token` data `{text}` (streamed answer text, repeated)
  - `event: final` data `Answer`
  - `event: error` data `{message}` (then the stream ends)
- `GET /api/evals/runs` → `[{id, created_at, label, n_questions, configs:[...]}]`; `GET /api/evals/runs/{id}` → full run JSON (§7); `GET /api/evals/latest` → the run marked as headline.

Types: `Hit = {chunk_id, document_id, title, source_type, department, issued_on, url, heading_path, text, score, rank, ranks:{bm25?, dense?, fused?, reranked?}}`; `HitLite = {chunk_id, document_id, title, heading_path, score, rank}`; `Answer = {question, config, abstained, abstain_reason?, answer_markdown, citations:[{marker, chunk_id, document_id, title, heading_path, quote, url, issued_on}], context_chunk_ids, timings_ms:{bm25, dense, fuse, rerank, generate, total}, model, usage:{input_tokens, output_tokens}}`.

Operational: CORS allow-list from config; per-IP token-bucket rate limit on `/api/ask` and `/api/search` (in-memory, pluggable); request IDs; structured JSON logs; timeouts on every external call; graceful degradation (if the LLM is unavailable `/api/ask` still returns the retrieved context with `abstained=true, abstain_reason="llm_unavailable"`); models loaded once at startup (lifespan) and warmed; `/api/health` is cheap. OpenAPI docs at `/api/docs`.

## 7. Evaluation (EVALS owner)
- **Golden set** `evals/golden/golden_v1.jsonl`, ≥ 90 questions: `{id, question, type: factual|numeric|procedural|definition|multi_passage|unanswerable, gold:[{document_id, passage}], reference_answer, notes}`. Gold is anchored by **verbatim passage text**, not chunk ids, so it survives re-chunking; a retrieved chunk counts as relevant when it is from `document_id` and covers ≥ 60% of the passage's tokens (configurable). ≥ 12 `unanswerable` questions (plausible, but not supported by the corpus). Questions must not copy the passage's wording.
- **Retrieval metrics** per config: recall@1/5/10, hit@5, MRR@10, nDCG@10, plus latency p50/p95. Bootstrap 95% confidence intervals (seeded).
- **Answer metrics** per config: faithfulness (Ragas), citation precision (share of shown citations whose quote verifies and whose chunk is relevant), answer correctness against `reference_answer` (LLM-judged, rubric in the repo), abstention precision/recall on the unanswerable subset.
- **Ablation runner**: `uv run python -m niyam.evals run --configs dense,bm25,hybrid,hybrid_rerank [--answers] [--label ...]` writes `evals/runs/<timestamp>_<label>.json` = `{id, created_at, label, git_sha, corpus:{documents, chunks}, models, golden:{version, n, by_type}, configs:{<name>:{retrieval:{...with ci}, answers?:{...}, latency_ms}}, per_question:[{id, type, question, per_config:{<name>:{ranks_of_gold, recall_at_5, rr, retrieved:[{chunk_id, document_id, rank, relevant}], answer?, faithfulness?, abstained?}}}]}`. Also writes a Markdown before/after table for the README.
- Threshold calibration for abstention, with the trade-off curve saved in the run.
- Tests: metrics on hand-computed examples; passage-to-chunk matching.

## 8. Frontend (FRONTEND owner) — see `web/DESIGN.md` for the full design direction
Routes: `/` (landing + ask), `/ask` (workspace: question, live retrieval pipeline, streamed cited answer, source viewer), `/evals` (ablation dashboard + per-question explorer), `/corpus` (what is indexed), `/how` (architecture, honest limitations). The retrieval pipeline visual is driven by the real `stage` events. Must work against the live API (`NEXT_PUBLIC_API_BASE`) and in a clearly labelled **sample-data mode** when the API is unreachable, using recorded real responses checked into `web/public/samples/`.

## 9. Definition of done
`make setup && make ingest && make eval && make dev` works from a clean clone with a Gemini key; `docker compose up` serves the app; CI is green (lint, type-check, tests, both image builds); README states the real corpus size and the real before/after table with the command that reproduces it; known limitations are written down.
