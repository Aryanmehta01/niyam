# Niyam

**Niyam** (नियम, "rule") answers questions about Reserve Bank of India regulations from a corpus of 823
RBI documents (19,367 chunks), with citations whose quoted text is checked against the source chunk
on the server before it is shown. When the retrieved text does not support an answer, it says
"Not found in the indexed RBI documents" instead of guessing. Every retrieval configuration
(dense, BM25, hybrid, hybrid + cross-encoder reranker) is switchable per request and measured on a
93-question golden set with bootstrap confidence intervals. The numbers below are from that
harness. Where a difference is not statistically distinguishable from zero, this README says so.

> **Not legal advice.** Niyam is an engineering project, not a compliance tool. The corpus is a
> snapshot: documents issued up to 30 November 2026, fetched on 3 December 2026
> (`issued_range`, `last_fetched_at` in `data/processed/corpus_stats.json`). Later circulars,
> annex PDFs and formula images are not in it. Check the source document on rbi.org.in before
> relying on anything.

## Retrieval results (run v1)

Run `20261202T213049Z_v1`, 78 answerable questions out of 93, strict matching. Mean with 95%
percentile-bootstrap CI (2,000 resamples, seed 0). Latency is the median retrieval time, one
request at a time, on the 8 GB development laptop, with no LLM involved. Source:
[`evals/runs/20261202T213049Z_v1.md`](evals/runs/20261202T213049Z_v1.md) (full data in the `.json`
beside it). These retrieval numbers are final for v1.

| config | Recall@5 | MRR@10 | nDCG@10 | p50 ms |
|---|---|---|---|---|
| `dense` (bge-small, pgvector HNSW) | 0.735 [0.65, 0.83] | 0.594 [0.51, 0.69] | 0.645 [0.57, 0.72] | 79 |
| `bm25` (bm25s) | 0.761 [0.67, 0.84] | 0.579 [0.50, 0.67] | 0.638 [0.56, 0.71] | 1 |
| `hybrid` (RRF, k=60) | 0.812 [0.72, 0.89] | 0.646 [0.57, 0.73] | 0.702 [0.63, 0.77] | 81 |
| `hybrid_rerank` (cross-encoder over top 30) | 0.812 [0.72, 0.89] | 0.708 [0.62, 0.79] | 0.747 [0.67, 0.82] | 1497 |
| `hybrid_rerank@top_n=20` (variant) | 0.780 [0.69, 0.87] | 0.689 [0.60, 0.77] | 0.722 [0.64, 0.80] | 1040 |

**What the paired bootstrap says.** The per-config CIs overlap, so the claims rest on a paired
bootstrap of the per-question differences (same file, "Differences" table, and `comparisons` in the
JSON):

- **Hybrid vs dense:** Recall@5 +0.077 [-0.02, +0.17]. The CI includes zero, so on 78 questions
  the recall gain is not established. MRR@10 +0.052 [-0.01, +0.12] also includes zero. nDCG@10
  +0.057 [+0.00, +0.11] is marked significant, but only just: the lower bound rounds to zero.
- **BM25 vs dense:** no difference is distinguishable from zero on any metric.
- **Reranker vs dense:** MRR@10 +0.114 [+0.03, +0.19] and nDCG@10 +0.103 [+0.03, +0.17] are
  significant. Recall@5 +0.077 [-0.03, +0.18] is not.
- **Reranker vs hybrid:** Recall@5 is tied (difference 0.000). The reranker moves the right passage
  up but does not find passages that hybrid missed. Its MRR@10 gain over hybrid, +0.062
  [-0.01, +0.13], is not significant. Its Recall@1 gain, +0.100 [+0.006, +0.192], is (`comparisons`
  in the run JSON).
- **20 instead of 30 rerank candidates:** this cuts median latency from 1497 to 1040 ms. It scores
  lower on every metric, for example Recall@5 0.780 vs 0.812, a paired difference of -0.032
  [-0.071, 0.000]. The CI reaches zero, so the loss is not established either, but the direction
  is consistent. The default stays at 30.

The cross-encoder accounts for nearly all of `hybrid_rerank`'s latency. A separate measurement under
lighter load put it at about 38 ms per passage and a `hybrid_rerank` p50 of 1165 ms
([`backend/niyam/retrieval/README.md`](backend/niyam/retrieval/README.md), "Measured on the full
corpus").

**Strict vs any-document matching.** RBI issues near-identical Directions for each entity type, so
the same paragraph often exists verbatim in several documents. *Strict* matching, used for the
headline, counts a chunk only if it comes from the gold document, because the question names the
entity. *Any-document* matching also accepts the same text from a twin document, as a diagnostic.
Of the gold passages missed at rank 5 under strict matching, the following share had their text
retrieved in the top 5 from another document:

| config | strict misses@5 found in another document |
|---|---|
| `dense` | 3 of 25 (12%) |
| `bm25` | 1 of 25 (4%) |
| `hybrid` | 3 of 19 (16%) |
| `hybrid_rerank` | 2 of 17 (12%) |
| `hybrid_rerank@top_n=20` | 3 of 21 (14%) |

So most strict misses are real retrieval misses, not cases where the right text came back from the
wrong entity's Direction.

## Answer quality

<!-- ANSWER_METRICS_V2 -->

### What the first evaluation caught

Run v1 also generated answers for `dense` and `hybrid_rerank` and started judging them. Its answer
metrics are **partial**. The Gemini free-tier daily quota ran out during judging, so only part of
each set was scored (`status: partial` and `status_reason` in the run JSON). They are not reported
here as results. What v1 is useful for is the two defects it exposed:

1. **The citation verifier dropped valid citations.** The model sometimes labelled a citation with
   the chunk id (`[19873]`) instead of the marker number (`[1]`). The verifier matched only marker
   numbers. It discarded those citations even though their quotes were in the cited chunk, removed
   the sentences left without one, and then abstained for lack of verified citations. With
   `hybrid_rerank`, 14 of 78 answerable questions were refused (run v1 Markdown). In the run JSON,
   8 of those 14 have `abstain_reason: no_verified_citations` and 6 have `not_answerable`. The
   verifier now resolves a chunk-id marker to the chunk it names
   ([`backend/niyam/generation/verify.py`](backend/niyam/generation/verify.py)). The rule that the
   quote must occur in that chunk is unchanged.
   <!-- SOURCE NEEDED: "7 of the 14 are recovered by the fix when replayed offline" is not recorded in any committed file; add it here once the replay output is in the repo. -->
2. **The per-document context cap was too tight.** v1 allowed at most 3 chunks per document in the
   answer context (`settings.retrieval.max_chunks_per_document` in the run JSON). Answers that need
   several clauses of one long Direction lost some of them. The cap is now 5
   ([`backend/niyam/config.py`](backend/niyam/config.py)).

Because of the false abstentions, the abstention threshold could not be calibrated in v1. The
model alone already refused 17.9% of answerable questions, above the 10% ceiling the calibration
rule allows, so no threshold was chosen. The API runs on the uncalibrated fallback score gate of
-3.0 (`FALLBACK_THRESHOLD` in
[`backend/niyam/generation/abstain.py`](backend/niyam/generation/abstain.py)).

**Caveat on v2.** Both fixes were made after looking at evaluation results on these same 93
questions, and there is no separate held-out set. The v2 answer metrics are measured on the set
that motivated the fixes, so expect them to be somewhat better than performance on unseen
questions.

## Corpus

The corpus was crawled from rbi.org.in at one request per second plus up to 0.5 s of jitter, with
backoff on errors and an immediate stop if the site's firewall block page appears. Every response is
cached, so no URL is fetched twice ([`backend/niyam/ingest/README.md`](backend/niyam/ingest/README.md)).
Scope is "what is in force now". It covers current Master Directions (including the 19 FEMA
directions missing from the default listing), Master Circulars for FY2026–27, notifications from
2023–2026, RBI's list of standalone circulars, and FAQs. Every candidate is checked against RBI's
withdrawn-circulars list and for the "Withdrawn with effect from" banner
([`docs/RECON.md`](docs/RECON.md)).

All figures are from `data/processed/corpus_stats.json`. `data/` is generated and not committed
([`data/README.md`](data/README.md)). The same figures are served by `GET /api/corpus/stats`.

| source type | documents | chunks |
|---|---|---|
| Master Directions | 383 | 15,767 |
| Notifications | 355 | 1,221 |
| FAQs | 79 | 2,247 |
| Master Circulars (legacy) | 6 | 132 |
| **Total** | **823** | **19,367** |

- About 5.0 million tokens (5,045,775). Median chunk 286 tokens, p95 396, maximum 493.
  Documents issued 2002-11-16 to 2026-11-30.
- 122 of the documents are standalone circulars and 116 have a covering letter.
- **Excluded at crawl** (`crawl.excluded_by_reason`): 393 amendment directions, whose effect is
  already consolidated into the "Updated as on" text of the Directions they amend; 197 auction and
  UNSC/UAPA sanctions notices; 13 documents on RBI's withdrawn list.
- **In scope but not ingested:** 6 documents, 3 with no body and 3 empty (`parse_status`).
- **Known to be missing** (`coverage_gaps`): 928 annex or appendix PDFs linked from 300
  documents, and 203 images, mostly formulas, in 51 documents. The text keeps an
  `[image not reproduced]` marker where an image was.
- **Superseded documents:** 27 are marked superseded and their 440 chunks are excluded from
  retrieval by default. 12 rest on explicit evidence in RBI's own text: 5 repeal statements,
  5 entries in repeal lists and 2 title markers. The other 15 rest on a same-title version-group
  heuristic. One more repeal takes effect on 2027-04-01 and is recorded as pending
  (`superseded_by_source` in `corpus_stats.json`; the full decision list with evidence is in
  `data/processed/versions_report.json`).

## Golden set

[`evals/golden/golden_v1.jsonl`](evals/golden/golden_v1.jsonl) has 93 questions:

| type | factual | numeric | procedural | definition | multi_passage | unanswerable |
|---|---|---|---|---|---|---|
| questions | 23 | 20 | 14 | 10 | 11 | 15 |

- **Anchored to text, not chunk ids.** Each answerable question carries one or more verbatim gold
  passages from a named document (97 passages across 68 documents). A chunk counts as relevant
  when it comes from that document and covers at least 60% of the passage's tokens in in-order runs
  ([`evals/README.md`](evals/README.md), "Definitions"). The gold therefore survives re-chunking.
- **Linted.** `niyam.evals lint` checks that every passage occurs verbatim in the database. It
  rejects any question that shares a run of more than 5 tokens with its passage, and it checks the
  type distribution.
- **Unanswerable questions are plausible and on-topic.** Examples are near misses on entity scope,
  adjacent products and other regulators' rules. Each one records the negative searches that
  justify it ([`evals/golden/AUTHORING.md`](evals/golden/AUTHORING.md)).

**How it was made.** Two authors wrote separate halves (`evals/golden/parts/part_a.jsonl`,
`part_b.jsonl`). Each question was then verified by someone who had not written it and had no access
to the author's reasoning, following the checklist in `AUTHORING.md`. After an editing pass, the
changed questions were verified again. Five questions still had a fault after the third round of
verification. They were dropped rather than edited a third time, and are recorded with the finding
in [`evals/golden/dropped_v1.jsonl`](evals/golden/dropped_v1.jsonl). Every remaining question has a
`pass` verdict in [`evals/golden/review_v1.jsonl`](evals/golden/review_v1.jsonl).

**Limitation, stated plainly.** The authors, verifiers and editor were LLM agents working under the
project owner's direction. The independence is between separate agent sessions, not separate people.
A human review of a seeded, stratified sample of 16 questions by the project owner is **pending**.
The sheet is [`evals/golden/HUMAN_REVIEW_SAMPLE.md`](evals/golden/HUMAN_REVIEW_SAMPLE.md) and its
verdict lines are still blank. Until that review is done, treat the golden set as unaudited by a
human.

## How it works

```
 rbi.org.in ──1 req/s, cached──▶ ingest: crawl → parse → chunk → embed → load → versions → index
                                            │                                        │
                              Postgres 18 + pgvector (HNSW)                 bm25s index on disk
                                            │                                        │
 question ──▶ FastAPI ──▶ dense top 50 ─────┴──┐                    ┌───────────────┘
              /api/ask    BM25 top 50 ─────────┴──▶ RRF (k=60) ──▶ cross-encoder rerank (top 30)
                                                                       │
                     context: top 8, near-duplicate removal, twin cap 2, ≤5 chunks per document,
                              optional entity / type / department / date filters, superseded excluded
                                                                       │
                     score gate ──▶ Gemini, grounded prompt, JSON {answerable, answer, citations}
                                                                       │
                     quote verification (numbers and negations must match) ──▶ answer or abstain
                                                                       │
              SSE events: stage … context … token … final ──▶ Next.js web app
```

**Ingestion** ([`backend/niyam/ingest/README.md`](backend/niyam/ingest/README.md)). The parser walks
RBI's malformed HTML into headings, paragraphs (with printed paragraph numbers), tables, lists and
footnotes. Chunking is heading-aware and uses the embedding model's own tokenizer. It targets 350
tokens with a hard maximum of 520, never crosses a top-level heading or an FAQ question, avoids
splitting numbered clauses, and repeats table headers when a table is split. Each chunk keeps its
heading path, anchor URL and the footnotes it refers to. The embedded text is title, entity, heading
path and chunk text, because many Directions differ only by the entity they apply to. Every stage is
idempotent and keyed on content hashes, so chunk ids stay stable across re-runs. The `versions`
stage marks superseded documents from RBI's repeal wording and title markers, with a same-title
heuristic as a fallback. It changes metadata only.

**Retrieval** ([`backend/niyam/retrieval/README.md`](backend/niyam/retrieval/README.md)). There are
two arms. The dense arm uses `BAAI/bge-small-en-v1.5` (384 dimensions, fastembed on ONNX, CPU only)
with a pgvector HNSW index. The lexical arm is BM25 via `bm25s`. The two are fused with reciprocal
rank fusion (k = 60, top 50 from each arm), and the `Xenova/ms-marco-MiniLM-L-6-v2` cross-encoder
reranks the fused top 30. For the answer context, a "twin cap" allows at most two copies of the
same provision from different entity-specific Directions, without merging them. An entity filter
(`GET /api/entities`) restricts results to one entity type plus documents that apply to all.

**Generation** ([`backend/niyam/generation/`](backend/niyam/generation/)). One grounded prompt
treats retrieved text as delimited data. The model must return JSON:
`{answerable, answer, citations: [{marker, chunk_id, quote}]}`. The server keeps a citation only if
its quote occurs in the cited chunk. Matching is normalised for case, whitespace, quotes and
dashes, with a small fuzzy tolerance for long quotes, but numbers and words such as "not", "only",
"minimum" and "days" must match exactly. Sentences left without a verified citation are removed.
The system abstains when the model says the context is insufficient, when no citation survives, or
when the top rerank score is below the threshold. If the LLM is unavailable, the API still returns
the retrieved context with `abstain_reason: "llm_unavailable"`.

**API.** FastAPI. `POST /api/ask` streams Server-Sent Events: one `stage` event per retrieval
stage, then `context`, `token` (a provisional draft) and `final` (the verified answer). It also
serves `POST /api/search`, `GET /api/health`, `/api/corpus/stats`, `/api/documents`, `/api/chunks/{id}`,
`/api/entities` and `/api/evals/*`. OpenAPI docs are at `/api/docs`. Each `/api/ask` writes a
`query_log` row with the config, per-stage latency, retrieved ids, abstention and token usage. No IP
addresses are logged. Rate limiting is a per-client token bucket.

**Frontend** ([`web/README.md`](web/README.md), [`web/DESIGN.md`](web/DESIGN.md)). Next.js 16 (App
Router), React 19, strict TypeScript, CSS Modules, GSAP. The routes are `/`, `/ask` (with the
retrieval stages drawn from the real `stage` events, the streamed answer and a source viewer),
`/evals` (the ablation and a per-question explorer), `/corpus` and `/how`. When the API is
unreachable, the app switches to a labelled sample-data mode.

## Run it

Prerequisites: macOS with Homebrew `postgresql@18` and pgvector, `uv`, Node.js (CI uses 22), and a
Gemini API key for answers. Retrieval works without a key.

```bash
make setup          # uv sync from the lock, npm ci, create + migrate the local DB, download models (~150 MB)
# put GEMINI_API_KEY in .env (created from .env.example)
make ingest         # crawl → parse → chunk → embed → load → versions → BM25; INGEST_ARGS="--limit 50" for a quick run
make eval           # full ablation with answers; writes evals/runs/
make dev            # API on :8000 (reload) and web on :3000
```

Other targets (all in the [`Makefile`](Makefile); `make help` lists them): `make eval-retrieval`
(no LLM calls), `make api`, `make web`, `make smoke`, `make test` (skips tests marked `llm`),
`make lint`, `make fmt`, `make check`, `make migrate`, `make db-reset`, `make db-shell`, `make models`,
`make seed-dump`, `make seed-check`, `make docker-smoke`, `make push-corpus`, `make deploy-fly`.
`make smoke` checks the `make dev` API on :8000; against the compose stack use `make docker-smoke` (:8001).

If the checkout is in an iCloud-synced folder, `make setup` puts the virtualenv, `node_modules` and
`data/*` in `*.nosync` directories behind symlinks ([`docs/OPERATIONS.md`](docs/OPERATIONS.md)).
Cloning outside iCloud avoids this.

## Reproduce the evaluation

Run these from `backend/`. Answer metrics need `uv sync --extra evals` (`make setup` installs all
extras). The full command list is in [`evals/README.md`](evals/README.md).

```bash
uv run python -m niyam.evals lint                                    # validate the golden set against the DB
uv run python -m niyam.evals run --configs dense,bm25,hybrid,hybrid_rerank \
    --variant hybrid_rerank@top_n=20 --answers                       # the v1 command
uv run python -m niyam.evals run --configs dense,bm25,hybrid,hybrid_rerank   # retrieval only, no API key
uv run python -m niyam.evals report latest                           # Markdown tables
uv run python -m niyam.evals diagnose RUN_ID --config hybrid_rerank  # offline: why answerable questions were refused
uv run python -m niyam.evals run --answers --cache-only              # replay from the LLM caches, zero live calls
```

Every LLM call goes through one rate limiter and an on-disk cache. A run stopped by the daily quota
is saved as `partial`, and re-running the same command the next day resumes from the cache. Answer
metrics use Ragas faithfulness and an LLM-judged correctness rubric
([`backend/niyam/evals/rubrics/answer_correctness.md`](backend/niyam/evals/rubrics/answer_correctness.md)).
They also cover citation precision and abstention precision and recall (definitions in
`evals/README.md`). The numbers depend on the corpus snapshot, so a fresh crawl will not reproduce
them exactly.

## Containers and deployment

```bash
make docker-build                              # api + web images
make docker-up                                 # db → migrate → api → web, waits for health (web + api together not yet verified, see table)
make docker-seed-raw                           # optional: reuse the host crawl cache
make docker-ingest INGEST_ARGS="--limit 20"    # ingest into the compose DB, restart the API, full smoke test
make docker-down
```

Compose binds everything to 127.0.0.1 on host ports **5433** (Postgres), **8001** (API) and **3001**
(web), so it can run alongside `make dev` and a Homebrew Postgres on 5432
([`docker-compose.yml`](docker-compose.yml)). The models are baked into the API image. The planned
production topology is the web app on Vercel, the API on Fly.io (Singapore, 2 GB, one worker, scale
to zero), Postgres on Neon, and the corpus copied with `make push-corpus`. A Render blueprint is
the alternative. Steps, sizing and costs are in [`docs/DEPLOY.md`](docs/DEPLOY.md) and the day-2
runbook is [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

**Verification status, honestly:**

| what | status |
|---|---|
| API stack in Docker, locally | **Verified.** Images built, `docker compose up --wait db api` (db, migrate, api), ingest of 20 documents, smoke test passed |
| Web image | **Built and served standalone.** Web and API have not been run together in one compose stack |
| CI (`.github/workflows/ci.yml`, `eval.yml`) | **Written and linted, never run on GitHub.** `eval.yml` runs on a committed 126-document seed corpus (`evals/seed/`), labelled not headline |
| Fly.io / Render / Neon / Vercel | **Configs written** (`deploy/fly.toml`, `deploy/render.yaml`, `docs/DEPLOY.md`). **Nothing has been deployed** |

## Limitations and known issues

- **Supersession by content is not detected.** A later document that changes a rule in an older,
  differently titled document is not marked. The prompt tells the model to prefer the later date
  and name the earlier document, which has been checked on only one example.
- **Near-identical Directions per entity type.** The same provision often exists in many
  Directions; the KYC Directions alone exist for 11 entity types ([`docs/RECON.md`](docs/RECON.md)).
  The twin cap and the entity filter reduce the crowding, but an unfiltered question
  can still be answered from another entity's Direction when that one ranks first. The twin
  threshold was set from similarity distributions, not tuned on the golden set.
- **Annex PDFs and formula images are not ingested.** That is 928 annex PDFs and 203 images
  (`corpus_stats.json`, `coverage_gaps`). Questions whose answer lives in an annex or a formula
  cannot be answered.
- **6 in-scope documents are not ingested**, 3 with no body and 3 empty (`parse_status`).
- **Small FAQ chunks.** An FAQ chunk never crosses a question, so short answers make short chunks:
  345 chunks are under 50 tokens, 267 of them from FAQs (`token_histogram` in `corpus_stats.json`;
  per-type count from `data/processed/chunks/`). These carry little context for ranking.
- **Parser artefacts left in place.** A few known artefacts, such as a duplicated footnote line and
  a merged table cell, are unfixed on purpose. Re-parsing would change chunk ids and text that the
  golden set and the v1 run refer to.
- **One-word FAQ answers cannot be cited.** The verifier rejects quotes shorter than 12 characters
  (`MIN_QUOTE_CHARS` in `verify.py`), because a bare "Yes" or a number proves nothing. A correct
  answer resting only on such text is refused.
- **Statistical power.** With 78 answerable questions, CIs are roughly ±0.08–0.10 on Recall@5, and
  several real-looking differences are not significant (see above). There is no held-out set.
- **Abstention is uncalibrated.** v1 could not calibrate the score gate (see "Answer quality"),
  so the API uses a fallback threshold.
- **Free-tier LLM.** Generation and judging use `gemini-3.5-flash-lite` on Gemini's free tier.
  Daily quotas stop evaluation runs part-way, and the same model generates and judges. Judge
  calls are cached so runs resume.
- **One embedding model and one reranker, no GPU.** Both are small CPU models chosen to fit an
  8 GB laptop. Only this pair appears in the committed evaluation runs.
- **Reranker latency.** The cross-encoder adds over a second per question on CPU (p50 1497 ms in
  run v1). Reranking 20 candidates instead of 30 saves about 30% of that, at a recall cost
  that the data cannot yet rule out.
- **Sample-data fixtures are placeholders.** The files in `web/public/samples/` are generated
  specimen data, labelled as such in the UI, not recordings of real responses yet
  ([`web/README.md`](web/README.md)).

## Project layout

```
niyam/
  SPEC.md  Makefile  docker-compose.yml  .env.example
  backend/
    niyam/
      ingest/       crawl, parse, chunk, embed, load, versions, stats
      retrieval/    embedder, BM25, pgvector store, RRF, reranker, context selection
      generation/   prompt, LLM clients (gemini | anthropic | fake), citation verification, abstention
      api/          FastAPI app, routes, SSE, rate limiting, query log
      evals/        golden-set tooling, metrics, bootstrap, ablation runner, judge
      db/           schema.sql, pool, migrate
    tests/          chunker, parser, versions, retrieval, verification, evals, API contract
  evals/
    golden/         golden_v1.jsonl, review_v1.jsonl, dropped_v1.jsonl, AUTHORING.md
    runs/           committed run JSON + Markdown
    seed/           mini_corpus.dump + manifest.json (126 documents, for CI; not headline)
  web/              Next.js app
  deploy/           fly.toml, render.yaml
  docs/             RECON.md, DEPLOY.md, OPERATIONS.md, recon-scripts/
  scripts/          smoke.sh, push_corpus.sh, prefetch_models.py, build_seed.sh, check_seed.sh
  .github/workflows ci.yml, eval.yml
  data/             generated, gitignored
```

## Tech stack

Python 3.12 (uv, lockfile), FastAPI, uvicorn, sse-starlette, psycopg 3, pydantic v2, structlog,
tenacity. PostgreSQL 18 with pgvector (HNSW, cosine). fastembed (ONNX, CPU) with
`BAAI/bge-small-en-v1.5` and `Xenova/ms-marco-MiniLM-L-6-v2`. bm25s. BeautifulSoup and lxml for
parsing. rapidfuzz for quote matching. google-genai (Gemini), with an optional Anthropic provider
and a deterministic fake for tests. Ragas for faithfulness. Next.js 16, React 19, TypeScript, GSAP.
Docker and Docker Compose, GitHub Actions, and Fly.io, Render, Neon and Vercel configs.

## Source, attribution and licence

All regulatory text is the work of the **Reserve Bank of India** (https://www.rbi.org.in) and belongs
to it. Every document and chunk keeps its source URL. The text is reproduced without modification,
apart from whitespace, table rendering, footnote markers and the image placeholder. This is under
the terms of RBI's website disclaimer, as recorded in [`docs/RECON.md`](docs/RECON.md):

> "The material featured on this website may be reproduced accurately and without modification,
> subject to appropriate acknowledgement of the RBI as the source. However, the permission to
> reproduce this material does not extend to any material which is identified as being copyright of
> a third party."

RBI's `robots.txt` could not be retrieved (the site's firewall answers it with HTTP 418), so no
robots rules could be followed explicitly. The crawl stays at one request per second and stops on
any block signal ([`docs/RECON.md`](docs/RECON.md), section 4).

Software licence: **No licence chosen yet.**
