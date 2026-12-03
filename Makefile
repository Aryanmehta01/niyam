# Niyam developer commands. `make` or `make help` lists them.
# Local Postgres is Homebrew postgresql@18 (+ pgvector); containers are optional (`docker-*`).

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

BACKEND := backend
WEB := web
UV := uv
UV_RUN := cd $(BACKEND) && $(UV) run --locked
PG_BIN ?= $(shell [ -d /opt/homebrew/opt/postgresql@18/bin ] && echo /opt/homebrew/opt/postgresql@18/bin/ || echo)

# DATABASE_URL: environment > .env > spec default. Only localhost URLs may be reset.
DATABASE_URL ?= $(or $(shell grep -E '^DATABASE_URL=' .env 2>/dev/null | tail -1 | cut -d= -f2-),postgresql://localhost:5432/niyam)
DB_NAME := $(lastword $(subst /, ,$(firstword $(subst ?, ,$(DATABASE_URL)))))

# iCloud-synced checkouts (macOS, repo under ~/Documents or ~/Desktop with "Optimise Mac Storage")
# can have dependency files evicted. There, heavy local-only directories live in `*.nosync`
# siblings (iCloud skips those) behind symlinks: backend/.venv, data/{raw,processed,cache,index},
# web/node_modules. NOSYNC=0/1 overrides the detection; on Linux/CI it is 0 and nothing changes.
NOSYNC ?= $(if $(and $(filter Darwin,$(shell uname -s)),$(filter $(HOME)/Documents/% $(HOME)/Desktop/%,$(CURDIR))),1,0)
NOSYNC_DIRS := $(BACKEND)/.venv data/raw data/processed data/cache data/index $(WEB)/node_modules
ifeq ($(NOSYNC),1)
# uv writes straight into the real directory, so it never replaces the .venv symlink with a directory.
# An existing real .venv directory (pre-nosync checkout) is left alone and used as is.
ifneq ($(shell [ -d $(BACKEND)/.venv ] && [ ! -L $(BACKEND)/.venv ] && echo dir),dir)
export UV_PROJECT_ENVIRONMENT ?= $(CURDIR)/$(BACKEND)/.venv.nosync
endif
endif

# Persist fastembed models across reboots (fastembed's own default is a temp dir). Gitignored.
export FASTEMBED_CACHE_PATH ?= $(CURDIR)/data/cache/fastembed

EVAL_CONFIGS ?= dense,bm25,hybrid,hybrid_rerank
EVAL_ARGS ?= --answers
INGEST_ARGS ?=
BASE_URL ?= http://localhost:8000
COMPOSE ?= docker compose
# Host port of the compose API (docker-compose.yml defaults: db 5433, api 8001, web 3001).
DOCKER_API_URL ?= http://localhost:$(or $(API_PORT),8001)

##@ Setup

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"; printf "Usage: make \033[36m<target>\033[0m [VAR=value]\n"} \
	  /^[a-zA-Z0-9_.-]+:.*?##/ { printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2 } \
	  /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) }' $(MAKEFILE_LIST)
	@printf "\nVariables: DATABASE_URL=%s  EVAL_CONFIGS=%s  INGEST_ARGS='%s'  BASE_URL=%s  NOSYNC=%s\n" \
	  "$(DATABASE_URL)" "$(EVAL_CONFIGS)" "$(INGEST_ARGS)" "$(BASE_URL)" "$(NOSYNC)"

.PHONY: setup
setup: .env nosync-links ## Install backend (uv, from the lock) and web deps, create + migrate the local DB, fetch models
	cd $(BACKEND) && $(UV) sync --locked --all-extras
	@if [ -f $(WEB)/package-lock.json ]; then cd $(WEB) && npm ci; \
	  elif [ -f $(WEB)/package.json ]; then cd $(WEB) && npm install; \
	  else echo "web/package.json not found yet; skipping web deps"; fi
	$(MAKE) db-up
	$(MAKE) models

.PHONY: nosync-links
nosync-links: ## iCloud folders only: point .venv, data/* and node_modules at *.nosync dirs (no-op elsewhere)
ifeq ($(NOSYNC),1)
	@for d in $(NOSYNC_DIRS); do \
	  if [ -L "$$d" ] || [ -e "$$d" ]; then continue; fi; \
	  mkdir -p "$$(dirname "$$d")"; \
	  [ "$$(basename "$$d")" = .venv ] || mkdir -p "$$d.nosync"; \
	  ln -s "$$(basename "$$d").nosync" "$$d" && echo "linked $$d -> $$(basename "$$d").nosync"; \
	done
else
	@true
endif

.env:
	cp .env.example .env
	@echo "Created .env from .env.example; set GEMINI_API_KEY before 'make ingest' / 'make eval'."

.PHONY: models
models: ## Download the embedding + reranker models into $FASTEMBED_CACHE_PATH (one-off, ~150 MB)
	cd $(BACKEND) && $(UV) run --locked python ../scripts/prefetch_models.py

##@ Database (Homebrew postgresql@18 on localhost)

.PHONY: db-up
db-up: ## Start local Postgres, create the database if missing, apply the schema
	@brew services start postgresql@18 >/dev/null 2>&1 || true
	@for i in $$(seq 1 30); do $(PG_BIN)pg_isready -q -d "$(DATABASE_URL)" && break; sleep 1; done; \
	  $(PG_BIN)pg_isready -d "$(DATABASE_URL)" || { echo "Postgres is not accepting connections at $(DATABASE_URL)"; exit 1; }
	@$(PG_BIN)psql -d postgres -h localhost -Atc "select 1 from pg_database where datname='$(DB_NAME)'" | grep -q 1 \
	  || $(PG_BIN)createdb -h localhost "$(DB_NAME)"
	$(MAKE) migrate

.PHONY: migrate
migrate: ## Apply backend/niyam/db/schema.sql (idempotent)
	$(UV_RUN) python -m niyam.db.migrate

.PHONY: db-reset
db-reset: ## DROP and recreate the local database (asks first; FORCE=1 skips the prompt)
	@case "$(DATABASE_URL)" in *localhost*|*127.0.0.1*) ;; \
	  *) echo "Refusing to reset a non-local database: $(DATABASE_URL)"; exit 1;; esac
	@if [ "$(FORCE)" != "1" ]; then read -r -p "Drop database '$(DB_NAME)' and all ingested data? [y/N] " a; [ "$$a" = y ]; fi
	$(PG_BIN)dropdb -h localhost --if-exists --force "$(DB_NAME)"
	$(PG_BIN)createdb -h localhost "$(DB_NAME)"
	rm -rf data/index
	$(MAKE) migrate

.PHONY: db-shell
db-shell: ## Open psql on DATABASE_URL
	$(PG_BIN)psql "$(DATABASE_URL)"

.PHONY: seed-dump
seed-dump: ## Build evals/seed/mini_corpus.dump: golden docs + ~60 fixed distractors (reads DATABASE_URL read-only)
	scripts/build_seed.sh "$(DATABASE_URL)"

SEED_CONFIGS ?= bm25

.PHONY: seed-check
seed-check: ## Restore the seed into a throwaway DB, lint the golden set, run a retrieval-only ablation
	scripts/check_seed.sh "$(SEED_CONFIGS)"

##@ Pipeline

.PHONY: ingest
ingest: ## Crawl, parse, chunk, embed, load, build BM25 (INGEST_ARGS="--limit 50" for a quick run)
	$(UV_RUN) python -m niyam.ingest all $(INGEST_ARGS)

.PHONY: eval
eval: ## Run the ablation (EVAL_CONFIGS=..., EVAL_ARGS="--answers --label x"); writes evals/runs/
	$(UV_RUN) python -m niyam.evals run --configs $(EVAL_CONFIGS) $(EVAL_ARGS)

.PHONY: eval-retrieval
eval-retrieval: ## Retrieval-only ablation (no LLM calls, no API key needed)
	$(UV_RUN) python -m niyam.evals run --configs $(EVAL_CONFIGS)

##@ Run

.PHONY: dev
dev: ## Run API (:8000, reload) and web (:3000) together; Ctrl-C stops both
	@$(MAKE) -j2 api web

.PHONY: api
api: ## Run the API with auto-reload on :8000
	$(UV_RUN) uvicorn niyam.api.main:app --reload --host 127.0.0.1 --port 8000

.PHONY: web
web: ## Run the Next.js dev server on :3000
	cd $(WEB) && npm run dev

.PHONY: smoke
smoke: ## Contract smoke test against BASE_URL (default http://localhost:8000)
	scripts/smoke.sh "$(BASE_URL)"

##@ Quality

.PHONY: test
test: ## Backend tests (tests marked `llm` are skipped)
	$(UV_RUN) pytest -m "not llm" $(PYTEST_ARGS)

.PHONY: lint
lint: ## ruff (lint + format check), mypy, web lint + typecheck
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) mypy niyam
	@if [ -f $(WEB)/package.json ]; then cd $(WEB) && npm run lint && npm run typecheck; fi

.PHONY: fmt
fmt: ## Auto-format and auto-fix (ruff; web `npm run format` if defined)
	$(UV_RUN) ruff format .
	$(UV_RUN) ruff check --fix .
	@if [ -f $(WEB)/package.json ]; then cd $(WEB) && npm run --if-present format; fi

.PHONY: check
check: lint test ## Everything CI runs, except the image builds

##@ Containers (needs Docker or Colima)

.PHONY: docker-build
docker-build: ## Build the api and web images
	DOCKER_BUILDKIT=1 $(COMPOSE) build

.PHONY: docker-up
docker-up: ## Start db, migrate, api (:8001), web (:3001); wait for healthchecks; smoke-test health
	$(COMPOSE) up -d --wait db api web
	SMOKE_ALLOW_EMPTY=1 scripts/smoke.sh $(DOCKER_API_URL)

.PHONY: docker-seed-raw
docker-seed-raw: ## Copy the host crawl cache (data/raw) into the compose data volume, so ingest does not re-crawl
	@test -d data/raw || { echo "no data/raw on the host; ingest will crawl"; exit 0; }
	$(COMPOSE) --profile ingest run --rm --no-deps -v "$(realpath data/raw):/seed/raw:ro" \
	  --entrypoint sh ingest -c 'mkdir -p /app/data/raw && cp -a /seed/raw/. /app/data/raw/ && du -sh /app/data/raw'

.PHONY: docker-ingest
docker-ingest: ## Ingest into the COMPOSE db (INGEST_ARGS="--limit 20"), then restart the API and smoke-test
	$(COMPOSE) --profile ingest run --rm ingest all $(INGEST_ARGS)
	$(COMPOSE) restart api
	$(COMPOSE) up -d --wait api
	scripts/smoke.sh $(DOCKER_API_URL)

.PHONY: docker-smoke
docker-smoke: ## Contract smoke test against the compose API
	scripts/smoke.sh $(DOCKER_API_URL)

.PHONY: docker-down
docker-down: ## Stop the stack (keeps volumes; `docker compose down -v` also deletes db, models, data)
	$(COMPOSE) down

.PHONY: docker-logs
docker-logs: ## Follow api + web logs
	$(COMPOSE) logs -f api web

##@ Deploy (see docs/DEPLOY.md)

FLY_CONFIG ?= deploy/fly.toml

.PHONY: deploy-fly
deploy-fly: ## Build remotely and deploy the API to Fly.io (needs flyctl + `fly auth login`)
	fly deploy . --config $(FLY_CONFIG) --dockerfile backend/Dockerfile \
	  --ignorefile backend/Dockerfile.dockerignore --ha=false

.PHONY: push-corpus
push-corpus: ## Copy documents+chunks from DATABASE_URL to TARGET_DATABASE_URL (REPLACE=1 to overwrite)
	@test -n "$(TARGET_DATABASE_URL)" || { echo "set TARGET_DATABASE_URL"; exit 1; }
	scripts/push_corpus.sh "$(DATABASE_URL)" "$(TARGET_DATABASE_URL)" $(if $(filter 1,$(REPLACE)),--replace,)

##@ Housekeeping

.PHONY: clean
clean: ## Remove caches (keeps data/ and the venv)
	find $(BACKEND) -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache -o -name .mypy_cache -o -name .mypy_cache.nosync \) -prune -exec rm -rf {} +
