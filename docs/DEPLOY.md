# Deploying Niyam

A step-by-step path from a working local checkout to a public deployment in under an hour, plus
the reasoning behind each choice. Day-2 operations (logs, re-ingestion, evals, scaling) are in
[OPERATIONS.md](OPERATIONS.md).

Prices and limits below were read from the providers' pricing pages in December 2026; check them
again before you rely on them. Numbers marked **measured** were measured on the development
machine (Apple M2, 8 GB, macOS); everything else is marked as an estimate.

## 1. Recommended topology

```
 browser ──HTTPS──▶ Vercel (Next.js, web/)                    Hobby plan, $0
    │
    └──HTTPS (fetch + SSE)──▶ Fly.io app "niyam-api", region sin    scale-to-zero
                               shared-cpu-1x, 2 GB, 1 uvicorn worker
                               models baked into the image, BM25 built on boot
                                   │
                                   └──TLS──▶ Neon Postgres 18 + pgvector,      Free plan, $0
                                             aws-ap-southeast-1 (Singapore)
                               └──HTTPS──▶ Gemini API (google-genai)
```

* **Web on Vercel.** The Next.js app is static-heavy; Vercel's Hobby plan builds and serves it for
  free. The browser calls the API directly (`NEXT_PUBLIC_API_BASE`), so Vercel never proxies the
  SSE stream and its function time limits do not apply to answers.
* **API on Fly.io, Singapore.** Fly has no Mumbai region; `sin` is the closest to Indian users and
  sits next to Neon's Singapore region. Machines stop when idle and start on the next request, so
  an idle portfolio project costs almost nothing.
* **Postgres on Neon, Singapore.** Free plan, Postgres 18 with pgvector, scale-to-zero, and
  branching (useful for re-ingestion, see OPERATIONS.md).

### Neon vs Fly Managed Postgres

| | Neon Free | Fly Managed Postgres "Developer" |
|---|---|---|
| Price | $0 | $4.00 / month |
| Limits | 1 GB storage per project, 100 CU-hours per month, compute suspends after 5 min idle (cannot be disabled on Free) | Shared-1x, 256 MB RAM, storage up to 5 GB included |
| Postgres 18 + pgvector | yes | yes (Postgres 18 on v2 clusters) |
| Latency to the API | public TLS connection inside the same AWS/Fly metro, plus a wake-up on the first query after 5 min idle | private network, same region, always on |
| Extras | branches (cheap copy-on-write snapshots), point-in-time restore window | backups; no branching |
| Risk | Free projects inactive for 90 days may be deleted; 1 GB cap | 256 MB RAM is tight for an HNSW index that does not fit in cache |

**Recommendation: Neon Free.** $0 at idle and branching make re-ingestion and rollback simple.
Move to Fly Managed Postgres (or Neon Launch) if the corpus outgrows 1 GB or the wake-up latency
matters. Check the size of your local database before choosing:

```sql
SELECT pg_size_pretty(pg_database_size(current_database())) AS db,
       pg_size_pretty(pg_total_relation_size('chunks'))       AS chunks_with_indexes;
```

Estimate (not measured): about 6–8 KB per chunk including the 384-d vector, both text columns, the
tsvector, HNSW and GIN indexes, so ~50k chunks ≈ 300–400 MB, inside the 1 GB free cap.

### Alternative: Render

`deploy/render.yaml` is a Blueprint for the same container on Render (Singapore). It is simpler to
operate but more expensive: Render's 512 MB instances cannot hold both models, the smallest plan
that fits is `1c-2g` at **$25/month**, and paid Render services do not scale to zero. Use it if you
prefer Git-push deploys with no CLI; keep the database on Neon.

## 2. Sizing the API

**Memory, measured** with `scripts/prefetch_models.py --measure` (fastembed 0.9.1, onnxruntime 1.32):

| Point in the workload | Peak RSS |
|---|---|
| Python + fastembed imported | 82 MB |
| + `BAAI/bge-small-en-v1.5` loaded | 277 MB |
| + `Xenova/ms-marco-MiniLM-L-6-v2` loaded | 403 MB |
| After 3 × rerank of 30 ~300-token passages (the `/api/ask` workload) | **781 MB** |
| After a 64-passage bulk embed (ingest-like) | 781 MB |

Not included: the bm25s index (estimate: tens of MB for ~50k chunks), the DB pool, and request
buffers. Linux RSS can differ from macOS. Hence **2 GB** on Fly (`deploy/fly.toml`), 1.5 GB limit in
compose, and **one uvicorn worker** per machine: every worker loads its own copy of both models, so
scale out with machines, not workers. If `fly logs` ever shows an OOM kill, that is the first knob.

**CPU, measured:** one rerank of 30 passages took 0.9–1.5 s on the M2 while the machine was under
heavy load from other work (load average ~25); query embedding took 6 ms. A shared Fly vCPU is
slower than an M2 core; expect the rerank step to dominate `/api/ask` latency at a few seconds per
request (estimate). `[http_service.concurrency] soft_limit = 8` makes Fly start a second machine
before requests queue for long.

### Cold starts and warm-up

A request that hits a stopped machine waits for:

1. **Machine start** (Fly): a few seconds (estimate).
2. **Python imports + model load**: models are baked into the image at `/models` and loaded from
   local disk; **measured 0.2 s + 0.1 s** with a warm page cache (14 s + 11 s on first download,
   which the image avoids entirely). Expect a few seconds from a cold disk.
3. **Warm-up**: the lifespan runs one query embedding and one rerank so the first user request does
   not pay ONNX initialisation (`init_retrieval(warm=True)`).
4. **BM25**: see below.
5. **Neon wake-up** if the database had been idle more than 5 minutes (estimate: around a second).

uvicorn does not accept connections until the lifespan finishes, so Fly's proxy holds the first
request until the app is ready. The health check has a 60 s grace period. The frontend falls back to
its labelled sample-data mode if the API is unreachable, so a slow first request never shows a
blank page. To remove cold starts entirely set `min_machines_running = 1` (always-on cost, §8).

### How the BM25 index is built on boot

The API calls `get_lexical_index().ensure_ready()` at startup: it reads the persisted index from
`$DATA_DIR/index/bm25` and compares its fingerprint with the `chunks` table; if they differ or the
index is missing, it rebuilds from `chunks.embed_text` and persists it. A Fly machine gets a fresh
root filesystem from the image on every start, so in production the index is **rebuilt on every
cold start** (the startup log line `bm25_index_built ... seconds=` gives the real cost). For a
corpus of ~50k chunks this is an estimated few seconds plus the time to read `embed_text` from Neon.
If that becomes a problem, mount a 1 GB Fly volume at `/app/data/index` ($0.15/month) so the index
survives restarts; the fingerprint check keeps it correct after a re-ingest.
`LEXICAL_BACKEND=pg_fts` removes the build entirely but changes the lexical arm the published eval
numbers were measured with, so do not switch it in production without re-running the evals.

## 3. Getting the corpus into production

Two options:

* **A. Re-run ingest against the production `DATABASE_URL`.** Re-crawls or re-uses `data/raw`, re-embeds
  everything on your laptop, and writes row by row over the network. Slow, and the production rows
  are a re-computation rather than the rows the evals ran on.
* **B. Copy the rows you evaluated (`pg_dump` / `pg_restore`).** Recommended.
  `scripts/push_corpus.sh` (or `make push-corpus`) applies the schema on the target with
  `niyam.db.migrate`, dumps `documents`, `chunks` and the id sequence (custom format, data only,
  compressed), restores them in a single transaction, runs `ANALYZE`, and compares row counts plus
  an md5 over every `(chunk id, embedding)` on both sides. The published eval numbers therefore
  describe exactly what production serves, the dump is kept in `data/cache/backups/` as a rollback
  artifact, and when the target already has a corpus the script refuses unless `--replace` is given,
  backing up the old rows first. `query_log` is never copied or touched.

Tested locally between two Postgres 18 databases (6 documents / 20 chunks, checksums equal).

## 4. Secrets, CORS, rate limits

| Variable | Where | Notes |
|---|---|---|
| `DATABASE_URL` | `fly secrets` | Neon **direct** (non-pooled) connection string with `sslmode=require`. The API keeps its own pool (≤10 connections), so it does not need Neon's PgBouncer. |
| `GEMINI_API_KEY` | `fly secrets` | Without it the API still serves retrieval and returns `abstained=true, abstain_reason="llm_unavailable"`. |
| `CORS_ORIGINS` | `fly secrets` | Exact origins, comma-separated, e.g. `https://niyam.vercel.app,https://niyam.example.com`. Vercel preview URLs change per deploy; leave them out (previews fall back to sample mode) or add a stable branch alias. |
| `NEXT_PUBLIC_API_BASE` | Vercel env | Public by design; inlined into the browser bundle at build time, so redeploy the web app after changing it. |

Nothing secret is in `fly.toml`, `render.yaml`, the images, or the repo. `.env` is gitignored and
excluded from the Docker build context.

**Rate limits.** The API applies a per-client token bucket to `/api/search` and `/api/ask`
(`RATE_LIMIT_PER_MINUTE`, 20 in production). The client address is the real one because uvicorn runs
with `--proxy-headers` and `FORWARDED_ALLOW_IPS="*"`, which is safe only because the platform proxy is
the sole way to reach the machine. Buckets are in memory, so the limit is per machine. All LLM calls
also share one limiter per process (`LLM_RPM`, keep it at or below your Gemini quota). Fly's
`hard_limit = 25` concurrent requests per machine is the backstop.

## 5. Step by step (about 45 minutes)

Prerequisites (local): the corpus is ingested and evaluated (`make ingest && make eval`), `make test`
passes, and you have `flyctl` (`brew install flyctl`), a GitHub repo, and accounts on Fly.io
(card required), Neon and Vercel.

### 5.1 Neon (5 min)

1. Create a project: Postgres **18**, region **AWS Asia Pacific (Singapore)**.
2. Copy the **direct** connection string (turn off "Connection pooling" in the connect dialog). It
   looks like `postgresql://USER:PASSWORD@ep-xxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.

### 5.2 Corpus (5–10 min)

```bash
export NEON_URL='postgresql://...sslmode=require'      # keep it out of shell history if you can
make push-corpus TARGET_DATABASE_URL="$NEON_URL"
```

Expect `OK: target matches source.`

### 5.3 API on Fly (15 min)

```bash
fly auth login
fly apps create niyam-api-<something-unique>
# put that name in deploy/fly.toml (app = "...")
fly secrets set --config deploy/fly.toml --stage \
  DATABASE_URL="$NEON_URL" \
  GEMINI_API_KEY='...' \
  CORS_ORIGINS='https://<your-vercel-project>.vercel.app'
make deploy-fly        # remote build; release_command applies the schema; rolling deploy
fly logs --config deploy/fly.toml    # wait for "startup" and "bm25_index_built"
make smoke BASE_URL=https://niyam-api-<something-unique>.fly.dev
```

`--ha=false` (in `make deploy-fly`) creates one machine. Fly's default creates two; with
scale-to-zero the spare costs only its root filesystem while stopped, so add it later with
`fly scale count 2` if you want redundancy.

### 5.4 Web on Vercel (10 min)

1. Vercel → Add New → Project → import the repo. **Root Directory: `web`**. Framework: Next.js.
2. Environment variable: `NEXT_PUBLIC_API_BASE = https://niyam-api-<something-unique>.fly.dev`.
3. Deploy. Note the production domain; if it is not what you put in `CORS_ORIGINS`, run
   `fly secrets set --config deploy/fly.toml CORS_ORIGINS='https://<domain>'` (restarts the app).

### 5.5 Verify (5 min)

```bash
SMOKE_ORIGIN=https://<domain> SMOKE_REQUIRE_ANSWER=1 \
  scripts/smoke.sh https://niyam-api-<something-unique>.fly.dev
```

This checks health, search, one streamed answer with verified citations, and the CORS preflight
from the production origin. Then open the site, ask a question, and check the `/evals` page.

### Render instead of Fly

Render dashboard → New → Blueprint → this repo, Blueprint path `deploy/render.yaml`. It prompts for
`DATABASE_URL`, `GEMINI_API_KEY` and `CORS_ORIGINS`, builds `backend/Dockerfile` with the repo root
as context, runs the schema migration as the pre-deploy command, and health-checks `/api/health`.
Then do 5.4 with the `onrender.com` URL.

## 6. Building and running the images locally

Needs Docker (Docker Desktop, or `brew install colima docker docker-compose docker-buildx` and
`colima start --cpu 2 --memory 3 --disk 12`). The images and build cache need about 3–4 GB of disk
inside the VM; on a Mac with little free space prune as you go (`docker builder prune -af`,
then `colima ssh -- sudo fstrim -v /var/lib/docker` hands freed blocks back to macOS).

```bash
make docker-build                  # api + web images
make docker-up                     # starts db, runs migrate (one-shot), then api and web; waits for
                                   # their healthchecks; smoke-tests the api (health only)
make docker-seed-raw               # optional: copy the host crawl cache so ingest does not re-crawl
make docker-ingest INGEST_ARGS="--limit 20"    # into the COMPOSE db; restarts the API, full smoke
```

**Verification status (December 2026, Colima 0.10.3, Docker 29.5, compose 5.8):**

* **Verified in compose: the api stack.** `docker compose config`; api image build; `up --wait db api`
  (migrate exits 0 and `--wait` accepts it; api healthy on an empty database);
  `docker-seed-raw`; `ingest all --limit 20` into the compose database; api restart (BM25 index
  loaded from the volume); full `scripts/smoke.sh` PASS against `:8001` including CORS from
  `:3001`; limits applied (`docker inspect`); non-root users (api 10001, db `postgres`); named
  volumes owned by 10001; graceful stop in 0.5 s ("Application shutdown complete"; exit code 143 is
  uvicorn re-raising SIGTERM after a clean shutdown).
* **Verified standalone: the web image.** Built (329 MB, user 1001), run with a 384 MiB limit: `/`,
  `/ask`, `/evals`, `/corpus` and `/how` return 200, the compose healthcheck command succeeds, the
  bundle contains `localhost:8001`, 36 MiB RSS.
* **Not yet run together:** web and api in one `docker compose up` (the `web` →
  `api: service_healthy` dependency and the browser calling the containerised API). Low disk on the
  dev Mac prevented holding both images at once.

**Docker Desktop leftovers.** A `~/.docker/config.json` left by an uninstalled Docker Desktop
(`"credsStore": "desktop"`, `"currentContext": "desktop-linux"`, plugin symlinks into
`/Applications/Docker.app`) breaks Homebrew Docker: pulls fail on the missing credential helper and
`docker compose`/`docker buildx` are "unknown command". Either remove `credsStore` and
`currentContext` and add `"cliPluginsExtraDirs": ["/opt/homebrew/lib/docker/cli-plugins"]`, or
point the CLI at a clean config for these commands
(`export DOCKER_CONFIG=$HOME/.docker-colima` with that one-line `cliPluginsExtraDirs` config). The
verification above used the second approach.

Compose publishes Postgres on host port **5433**, the API on **8001** and the web app on **3001**, all
bound to 127.0.0.1, so it runs alongside `make dev` (8000/3000) and Homebrew Postgres (5432). The web
bundle is built against `http://localhost:${API_PORT:-8001}` and the API allows
`http://localhost:${WEB_PORT:-3001}`; `.env`'s `NEXT_PUBLIC_API_BASE`/`CORS_ORIGINS` are for `make dev`
and are not used by compose (override with `DOCKER_API_BASE` / `DOCKER_CORS_ORIGINS`). Ingest
artefacts live in the `niyam-data` named volume, isolated from the host's `./data`;
`NIYAM_DATA=./data` shares the host directory instead (on Linux, `sudo chown -R 10001:10001 data`).
For a smoke run without spending LLM quota: `LLM_PROVIDER=fake GEMINI_API_KEY= make docker-up`.

Measured with Colima (2 CPU, 3 GB, Docker 29.5) on the dev Mac, `LLM_PROVIDER=fake`:

| | |
|---|---|
| api image | 1.02 GB on disk, 302 MB compressed (venv 380 MB, models 152 MB, code 1.8 MB, evals 3.5 MB) |
| pgvector image | 702 MB on disk |
| api boot (empty DB / 273 chunks) | 2.8 s / 2.3 s to `startup`; healthy within one check interval |
| api memory | 289 MiB idle, 427 MiB after boot with corpus, 561 MiB after search + ask (limit 1.5 GiB) |
| ingest `--limit 20` (cached crawl) | 20 documents, 273 chunks; embedding 90 s on 2 CPUs; peak 1.21 GiB of its 1.5 GiB limit |
| db memory | 39 MiB (limit 512 MiB) |
| rerank of 30 candidates | ~1.85 s with `NIYAM_ONNX_THREADS=2` |

### Why models are baked into the image

The `models` build stage downloads both ONNX models (~150 MB on disk, measured) into `/models` and
the runtime sets `HF_HUB_OFFLINE=1`. Alternatives were a mounted volume or download-on-first-use.
Baking wins in production: no download on any cold start, no runtime dependency on the Hugging Face
Hub (rate limits, outages), and the image is a complete, immutable unit for rollback. The stage
depends only on `uv.lock` and the model build args, so code changes do not re-download. Compose
additionally mounts a `model-cache` named volume at `/models`: Docker seeds it from the image on
first use, and with `HF_HUB_OFFLINE=0` locally any extra model you experiment with persists across
rebuilds. If you change a default model, rebuild with
`--build-arg EMBEDDING_MODEL=... --build-arg RERANKER_MODEL=...` and `docker volume rm niyam_model-cache`.

## 7. Rollback

* **API (Fly):** `fly releases --config deploy/fly.toml --image` lists previous images;
  `fly deploy --config deploy/fly.toml --image registry.fly.io/<app>:deployment-<id>` redeploys one
  without rebuilding. Schema changes are additive (`CREATE ... IF NOT EXISTS`), so an older image
  runs against a newer schema.
* **API (Render):** Dashboard → Deploys → "Rollback" on any previous deploy.
* **Web (Vercel):** Deployments → previous production deployment → "Instant Rollback".
* **Corpus:** before a re-ingest, create a Neon branch (`pre-reingest-YYYYMMDD`); to roll back,
  restore the branch from it (Neon's "Restore" / reset-from-parent) or point `DATABASE_URL` at it.
  Without branches, `push_corpus.sh` left a `target_before_*.dump` in `data/cache/backups/`:
  truncate and `pg_restore --data-only` it, then restart the API so BM25 is rebuilt.

## 8. Cost per month

| | Idle (no traffic) | Always on |
|---|---|---|
| Vercel Hobby (web) | $0 | $0 (Hobby is for non-commercial use) |
| Neon Free (db) | $0 | $0 within 100 CU-hours; beyond that, Launch at $0.106 per CU-hour + $0.35 per GB-month |
| Fly API, shared-cpu-1x 2 GB, `sin` | stopped machine: rootfs at $0.15 per GB-month, roughly $0.20 for a ~1.3 GB image (estimate) | Fly lists $6.70 for 1 GB in its cheapest regions; 2 GB extrapolates to about $12–13, and `sin` is priced higher (estimate) |
| Egress | $0 | Fly Asia Pacific $0.04/GB; answers are small |
| **Total** | **≈ $0.20** (Fly's Free plan includes $5 of usage a month) | **≈ $13–15** |

Render alternative: $25/month for `1c-2g`, always on.
