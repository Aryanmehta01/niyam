#!/usr/bin/env bash
# Acceptance test for the seed corpus: restore evals/seed/mini_corpus.dump into a throwaway
# database, lint the golden set against it, run a retrieval-only ablation, drop the database.
#
#   scripts/check_seed.sh [CONFIGS]     # default bm25 (no models needed beyond what bm25 uses)
#   (or: make seed-check SEED_CONFIGS=dense,bm25,hybrid,hybrid_rerank)
#
# Uses its own DATA_DIR (data/cache/seed-check) and --out-dir, so neither the host's BM25 index
# nor evals/runs/ is touched. The numbers are seed-corpus numbers, NOT headline numbers.
set -euo pipefail

CONFIGS="${1:-bm25}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DUMP="$ROOT/evals/seed/mini_corpus.dump"
SERVER="${SEED_CHECK_SERVER:-postgresql://localhost:5432}"
DB="niyam_seed_check_$$"
URL="$SERVER/$DB"
WORK="$ROOT/data/cache/seed-check"
PG_BIN="${PG_BIN:-$( [ -d /opt/homebrew/opt/postgresql@18/bin ] && echo /opt/homebrew/opt/postgresql@18/bin/ || echo '')}"

[[ -f "$DUMP" ]] || { echo "no $DUMP; run make seed-dump" >&2; exit 1; }
admin() { "${PG_BIN}psql" "$SERVER/postgres" -X -v ON_ERROR_STOP=1 -qc "$1"; }
trap 'admin "DROP DATABASE IF EXISTS $DB" || true' EXIT

admin "CREATE DATABASE $DB"
mkdir -p "$WORK/data" "$WORK/runs"
cd "$ROOT/backend"
export DATABASE_URL="$URL" DATA_DIR="$WORK/data" LLM_PROVIDER=fake
uv run --locked python -m niyam.db.migrate
"${PG_BIN}pg_restore" --dbname="$URL" --data-only --no-owner --no-acl --single-transaction --exit-on-error "$DUMP"
"${PG_BIN}psql" "$URL" -X -Atc "select 'restored: ' || (select count(*) from documents) || ' documents, ' || (select count(*) from chunks) || ' chunks'"
uv run --locked python -m niyam.evals lint
uv run --locked python -m niyam.evals run --configs "$CONFIGS" --label seed-not-headline --out-dir "$WORK/runs"
echo "seed check passed (runs in $WORK/runs; seed corpus, not headline numbers)"
