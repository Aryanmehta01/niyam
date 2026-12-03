# syntax=docker/dockerfile:1.7
#
# Niyam API image.
#
# Build context is the REPO ROOT (the image needs backend/, scripts/ and evals/):
#   docker build -f backend/Dockerfile -t niyam-api .
# The ignore file for this Dockerfile is backend/Dockerfile.dockerignore
# (BuildKit picks it up automatically because it sits next to the Dockerfile).
#
# Stages
#   uv       pinned uv binary
#   deps     third-party dependencies only, from uv.lock (cached until the lock changes)
#   models   fastembed ONNX models downloaded into /models (cached until the lock or model args change)
#   builder  deps + the niyam project itself
#   runtime  slim final image: python + venv + source + models, non-root, no build tools, no secrets
#
# The `evals` extra (ragas, langchain, datasets) and the dev group are NOT installed:
# evaluation runs from a checkout with `make eval`, not inside the serving image.

ARG PYTHON_IMAGE=python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS deps
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app/backend
# Only the lock and pyproject are bound here, so editing application code never
# invalidates this (slow) layer. --extra anthropic keeps the alternative LLM provider usable.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=backend/uv.lock,target=/app/backend/uv.lock \
    --mount=type=bind,source=backend/pyproject.toml,target=/app/backend/pyproject.toml \
    uv sync --locked --no-dev --no-install-project --extra anthropic

# ---------------------------------------------------------------------------
FROM deps AS models
# Bake the models into the image: no download on a cold start (Fly/Render scale to zero),
# no runtime dependency on the Hugging Face Hub, and the image is the unit of rollback.
# Override with --build-arg if the retrieval owner changes the defaults in config.py.
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ARG RERANKER_MODEL=Xenova/ms-marco-MiniLM-L-6-v2
ENV FASTEMBED_CACHE_PATH=/models \
    EMBEDDING_MODEL=${EMBEDDING_MODEL} \
    RERANKER_MODEL=${RERANKER_MODEL} \
    HF_HUB_DISABLE_TELEMETRY=1
RUN --mount=type=bind,source=scripts/prefetch_models.py,target=/tmp/prefetch_models.py \
    /app/.venv/bin/python /tmp/prefetch_models.py \
    && rm -rf /models/.locks

# ---------------------------------------------------------------------------
FROM deps AS builder
COPY backend/pyproject.toml backend/uv.lock /app/backend/
COPY backend/niyam /app/backend/niyam
# Installs niyam itself (editable, so niyam.config.REPO_ROOT resolves to /app exactly as in a checkout).
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra anthropic \
    && /app/.venv/bin/python -m compileall -q /app/backend/niyam

# evals/ (golden set + committed runs, served by /api/evals/*), copied without failing when absent.
# No ingest artefacts are baked in: corpus stats come from the database and the BM25 index is
# rebuilt from it on boot, so the image is the same whichever machine builds it.
RUN --mount=type=bind,source=.,target=/ctx \
    mkdir -p /out/evals /out/data/processed /out/data/index /out/data/cache \
    && if [ -d /ctx/evals ]; then cp -a /ctx/evals/. /out/evals/; fi

# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ARG APP_UID=10001
ARG APP_GID=10001
RUN groupadd --system --gid "${APP_GID}" app \
    && useradd --system --uid "${APP_UID}" --gid app --home-dir /app --no-create-home --shell /usr/sbin/nologin app

# uvicorn reads WEB_CONCURRENCY, FORWARDED_ALLOW_IPS and UVICORN_* from the environment.
# One worker by default: each worker loads its own copy of both ONNX models (~0.8 GB peak RSS
# measured), so on small VMs scale out with machines, not workers. Platforms set
# FORWARDED_ALLOW_IPS='*' because only their proxy can reach the container.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    DATA_DIR=/app/data \
    EVALS_DIR=/app/evals \
    FASTEMBED_CACHE_PATH=/models \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    XDG_CACHE_HOME=/tmp/.cache \
    WEB_CONCURRENCY=1 \
    FORWARDED_ALLOW_IPS=127.0.0.1 \
    UVICORN_PORT=8000

WORKDIR /app

# Root-owned, read-only for the app user: code, venv, evals.
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/backend /app/backend
COPY --from=builder /out/evals /app/evals
# Writable by the app user: models (so a mounted named volume can cache extra models), data/.
COPY --from=models --chown=app:app /models /models
COPY --from=builder --chown=app:app /out/data /app/data

# Numeric so Kubernetes-style runAsNonRoot checks and host bind mounts can verify it.
USER ${APP_UID}:${APP_GID}
EXPOSE 8000

# /api/health is specified to be cheap; uvicorn only accepts connections after the lifespan
# (model load + warm-up + BM25 build) completes, so start_period covers a cold boot.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('UVICORN_PORT','8000'), timeout=4); sys.exit(0 if r.status == 200 else 1)"]

# Graceful shutdown: SIGTERM -> uvicorn stops accepting, finishes in-flight requests
# (including SSE streams) for up to 25 s, then runs the lifespan shutdown (closes the DB pool).
STOPSIGNAL SIGTERM
# --no-access-log: the app's RequestContextMiddleware already logs one structured line per request.
CMD ["uvicorn", "niyam.api.main:app", \
     "--host", "0.0.0.0", \
     "--proxy-headers", \
     "--no-access-log", \
     "--timeout-keep-alive", "5", \
     "--timeout-graceful-shutdown", "25", \
     "--no-server-header"]
