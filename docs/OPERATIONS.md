# Operating Niyam

Day-2 runbook for the deployment described in [DEPLOY.md](DEPLOY.md) (Vercel + Fly.io + Neon) and
for the local compose stack. Commands assume the repo root; Fly commands take
`--config deploy/fly.toml` (shown once, implied after).

## Developing inside an iCloud-synced folder

If the checkout lives under `~/Documents` or `~/Desktop` with iCloud Drive "Optimise Mac Storage"
on, macOS can evict local files to the cloud, including files inside the virtualenv, `node_modules`
and the data cache, which then fail in odd ways (missing `.so` files, slow imports). iCloud skips
any file or folder whose name ends in `.nosync`, so heavy local-only directories live in `*.nosync`
siblings behind relative symlinks:

| Path used by tools | Real directory |
|---|---|
| `backend/.venv` | `backend/.venv.nosync` |
| `data/raw`, `data/processed`, `data/cache`, `data/index` | `data/*.nosync` |
| `web/node_modules` (and `web/.next`, managed by the web app) | `web/node_modules.nosync` |

`make setup` creates missing links (`make nosync-links`) when it detects a checkout under
`~/Documents` or `~/Desktop` on macOS (`NOSYNC=1`; override with `NOSYNC=0|1`), and exports
`UV_PROJECT_ENVIRONMENT=backend/.venv.nosync` so uv always writes into the real directory and never
replaces the symlink. On Linux and in CI nothing of this happens. `*.nosync` is gitignored, the
Docker build context excludes it (`backend/Dockerfile.dockerignore` is an allow-list), and the
symlinks are relative, so `NIYAM_DATA=./data` (sharing the host data directory with compose) still
resolves inside containers.

**Recommended instead:** clone the repo outside iCloud (e.g. `~/code/niyam`); then none of the above
is needed.

## Health

| Check | How | Healthy means |
|---|---|---|
| Liveness/readiness | `GET /api/health` (Fly check every 30 s, Docker `HEALTHCHECK`, compose healthcheck) | HTTP 200 with `status`, corpus counts, model names, `index_built_at`. It is cheap: no model inference, no LLM call. uvicorn only answers once models are loaded and BM25 is ready, so 200 also means ready. |
| Contract | `scripts/smoke.sh <base-url>` (`make smoke BASE_URL=...`) | health → search → one streamed `/api/ask` → optional CORS preflight, each validated against SPEC §6. Exit 1 with the reason on any violation. Use `SMOKE_REQUIRE_ANSWER=1` in production (abstaining is otherwise accepted), `SMOKE_ORIGIN=https://<web-domain>` to check CORS, `SMOKE_ALLOW_EMPTY=1` for a stack with no corpus yet. |
| Platform | `fly status --config deploy/fly.toml`, `fly checks list` | machine `started` (or `stopped` when idle, which is normal), checks passing. |
| Database | Neon console → Monitoring; `make db-shell DATABASE_URL=...` | `select count(*) from chunks` matches `/api/health`. |

Run the smoke test after every deploy, corpus push, and secret change.

## Logs

The API logs structured JSON (structlog) to stdout: one `request` line per HTTP request with
`request_id`, method, path, status and `ms`; a `startup` line with total boot seconds and the LLM
provider/model/availability; `bm25_index_built` with chunk count and seconds whenever the lexical
index is rebuilt. No client IPs are logged. The `X-Request-ID` response header carries the same id,
so a user-reported problem can be traced: ask for the id (or read it in the browser dev tools),
then search the logs for it.

```bash
fly logs --config deploy/fly.toml                 # live tail
fly logs --no-tail | grep '"request_id": "<id>"'  # one request
docker compose logs -f api web                    # local stack (make docker-logs)
```

Fly keeps a short live log buffer only. For retention, ship logs with Fly's log shipper
(`fly-log-shipper` app → any Vector sink: Better Stack, Axiom, S3) — no code change needed.

**Per-query analytics** live in Postgres, not logs: `query_log` has one row per `/api/ask` (config,
per-stage latency, retrieved chunk ids with scores, abstained + reason, model, token usage, answer
hash; no personal data). Useful queries:

```sql
-- latency and abstention over the last day
SELECT config, count(*), round(avg((timings_ms->>'total')::numeric)) AS avg_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY (timings_ms->>'total')::numeric) AS p95_ms,
       round(100.0 * avg(abstained::int), 1) AS abstain_pct
FROM query_log WHERE created_at > now() - interval '1 day' GROUP BY config;

-- why it abstained
SELECT abstain_reason, count(*) FROM query_log
WHERE abstained AND created_at > now() - interval '7 days' GROUP BY 1 ORDER BY 2 DESC;
```

`abstain_reason = 'llm_unavailable'` spiking means the Gemini key, quota, or provider is failing:
check the `startup` log line (`llm_available`) and Gemini quota. Prune old rows if the free storage
cap gets close: `DELETE FROM query_log WHERE created_at < now() - interval '90 days';`.

## Common incidents

| Symptom | Likely cause | Action |
|---|---|---|
| Machine restarts, `Out of memory: Killed process` in `fly logs` | 2 GB too small for models + index + bursts | `fly scale memory 4096`; confirm `WEB_CONCURRENCY=1` |
| First request after idle takes long | cold start (machine + models + BM25 + Neon wake) | expected; see DEPLOY §2. If unacceptable set `min_machines_running = 1` in `deploy/fly.toml` and redeploy (always-on cost) |
| `/api/ask` 429 with `Retry-After` | per-IP token bucket | expected under abuse; raise `RATE_LIMIT_PER_MINUTE` via `fly secrets set` only if legitimate |
| Answers all abstain with `llm_unavailable` | Gemini key missing/invalid/over quota | `fly secrets set GEMINI_API_KEY=...`; check quota; lower `LLM_RPM` |
| Browser console: CORS error | web domain not in `CORS_ORIGINS` | `fly secrets set CORS_ORIGINS=https://a,https://b`; verify with `SMOKE_ORIGIN=... scripts/smoke.sh` |
| Health 200 but `documents: 0` | `DATABASE_URL` points at an empty database | check the secret; push the corpus (DEPLOY §3) |
| Deploy stuck in release command | Neon unreachable or suspended project | check Neon status/project; `fly releases` shows the failed release; the old version keeps serving |

## Re-ingestion

The crawl is polite (≤ 1 request/s) and cached under `data/raw`, so ingestion always runs on a
workstation, never on the serving machine.

1. Locally: `make ingest` (re-uses cached raw files; `INGEST_ARGS="--since 2026"` to limit). Loading
   upserts by `content_hash`, so unchanged documents are untouched.
2. Locally: `make eval` — the new corpus gets new numbers; commit the new run in `evals/runs/` and
   update the headline if it changed. Never publish numbers measured on a different corpus.
3. Production: snapshot first (Neon console → Branches → create `pre-reingest-YYYYMMDD` from main,
   or rely on the automatic `target_before_*.dump`), then
   `make push-corpus TARGET_DATABASE_URL="$NEON_URL" REPLACE=1`.
4. Restart the API so the BM25 fingerprint check rebuilds the index:
   `fly apps restart <app>` (or let the next cold start do it).
5. `make smoke BASE_URL=https://<app>.fly.dev`.

Rollback is in DEPLOY §7.

## Re-running evals

* Full ablation with answers (headline numbers): `make eval` (or
  `make eval EVAL_ARGS="--answers --label after-reranker-swap"`). Needs `GEMINI_API_KEY`; free-tier
  rate limits make it slow; the on-disk LLM cache under `data/cache` makes re-runs cheap.
* Retrieval only, no API key: `make eval-retrieval`.
* **Seed corpus** (`evals/seed/mini_corpus.dump` + `manifest.json`, 6.4 MB): every document the
  golden set cites (68) plus 58 distractors (126 documents, 2,790 chunks with embeddings). The
  distractors are non-gold, non-superseded documents with 1–80 chunks, ordered by
  `md5(id || ':niyam-seed-v1')` within each source type and taken by fixed quotas (24 master
  directions, 20 notifications, 14 FAQs, 2 master circulars; no master circular qualified, hence 58).
  `make seed-dump` rebuilds it with `scripts/build_seed.sh`: it reads `DATABASE_URL` in read-only
  transactions, copies the rows into a temporary database, dumps that, and drops it. The selection is
  deterministic (same source, same ids); the dump bytes differ between runs because pg_dump embeds
  a timestamp. Rebuild it after re-ingesting or changing the golden set, and commit both files.
* `make seed-check` (`scripts/check_seed.sh`) is the acceptance test: it restores the seed into a
  throwaway database, runs `niyam.evals lint` (all gold passages found verbatim) and a retrieval-only
  ablation (`SEED_CONFIGS`, default `bm25`) with its own `DATA_DIR` and `--out-dir` under
  `data/cache/seed-check/`, so the host BM25 index and `evals/runs/` are untouched, then drops the
  database. Last run: 93 questions, lint 0 errors/0 warnings; `bm25` R@5 0.861, MRR@10 0.670.
  **Those are seed corpus numbers, not headline numbers:** with ~19k fewer distractor chunks,
  retrieval is far easier than on the full corpus.
* In CI: Actions → "Eval (seed corpus, not headline)" → Run workflow. It restores the seed into a
  pgvector service container, lints, runs the ablation, and posts the table under the heading "Seed
  corpus, not headline"; the JSON is an artifact, never committed. The image job in `ci.yml` also
  restores the seed and runs the full `scripts/smoke.sh` contract (fake LLM) against the api image.
* After changing models or `ABSTAIN_THRESHOLD`, re-run the evals before deploying, then redeploy
  (models are baked into the image: `--build-arg EMBEDDING_MODEL=... RERANKER_MODEL=...`).

## Scaling path

In order of when each becomes worth it:

1. **Vertical, then horizontal API.** One worker per machine (models are per process). Raise memory
   first (`fly scale memory`), then add machines (`fly scale count 2`, or let `soft_limit`-driven
   auto-start handle bursts with `min_machines_running = 0`). Reranking is the CPU hot spot;
   `fly scale vm performance-1x` before adding many shared machines.
2. **Caching.** Identical questions are common on a public demo. Cache `/api/search` results and
   final `Answer` payloads keyed by (normalised question, config, filters, corpus fingerprint) — in
   process first, then Redis (Upstash/Fly) once there are several machines. Invalidate by including
   the corpus fingerprint in the key, which re-ingestion changes.
3. **Shared rate limiting.** The token bucket is in memory and per machine; the limiter is a
   protocol (`niyam/api/ratelimit.py`), so a Redis-backed implementation drops in when there are
   several machines.
4. **Read replicas.** Retrieval is read-only; only `query_log` inserts write. Neon read replicas
   (or a Fly Postgres replica) can take the dense/BM25-hydration reads via a second
   `DATABASE_URL_READ`, with `query_log` writes staying on the primary (or moving to a queue).
5. **Lexical search off the API process.** Today each machine builds and holds its own bm25s index on
   boot. Options, cheapest first: persist it on a Fly volume; build it once at ingest time and ship
   it as an artifact (object storage) that machines download; move to Postgres-native BM25
   (ParadeDB `pg_search` or `VectorChord-bm25`) so lexical and dense retrieval share the database;
   or a search service (OpenSearch/Typesense/Meilisearch) when the corpus or traffic outgrows a
   single process. Each change to the lexical arm requires re-running the ablation.
6. **Job queue for ingestion.** When ingestion has to run on a schedule (RBI publishes new
   circulars weekly), move it from a laptop to a worker: a scheduled Fly Machine
   (`fly machine run --schedule daily ... python -m niyam.ingest all --since <date>`) for the simple
   case, or a queue (Postgres-backed such as Procrastinate, or Redis/RQ) with crawl → parse → embed →
   load as separate idempotent jobs, writing into a Neon branch that is promoted after the eval
   gate passes.
7. **Vector index tuning.** HNSW (`m=16, ef_construction=64`) is fine to a few hundred thousand
   chunks; beyond that, tune `hnsw.ef_search`, consider halfvec (pgvector) to halve memory, and
   size the database compute so the index stays in cache.
