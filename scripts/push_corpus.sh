#!/usr/bin/env bash
# Copy the evaluated corpus (documents + chunks, embeddings included) from one Postgres to another.
#
#   scripts/push_corpus.sh SOURCE_DATABASE_URL TARGET_DATABASE_URL [--replace]
#
# Typical use: SOURCE = your local DB that `make ingest` + `make eval` ran against,
#              TARGET = the production DB (Neon / Fly Postgres). The target gets byte-for-byte the
#              rows the published eval numbers were measured on; nothing is re-crawled or re-embedded.
#
# Steps: schema via niyam.db.migrate on the target -> pg_dump (custom format, data only) of
# documents/chunks/chunks_id_seq -> optional TRUNCATE on the target (--replace) -> pg_restore in a
# single transaction -> ANALYZE -> row counts and an embedding checksum compared on both sides.
# query_log is never copied. The dump is kept under data/cache/backups/ as a rollback artifact.
#
# Needs pg_dump/pg_restore/psql >= the server major version (18): Homebrew postgresql@18.
set -euo pipefail

SRC="${1:?usage: push_corpus.sh SOURCE_URL TARGET_URL [--replace]}"
DST="${2:?usage: push_corpus.sh SOURCE_URL TARGET_URL [--replace]}"
REPLACE="${3:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PG_BIN="${PG_BIN:-$( [ -d /opt/homebrew/opt/postgresql@18/bin ] && echo /opt/homebrew/opt/postgresql@18/bin/ || echo '')}"

redact() { sed -E 's#(://[^:/@]+):[^@]*@#\1:***@#' <<<"$1"; }
q() { "${PG_BIN}psql" "$1" -X -v ON_ERROR_STOP=1 -Atc "$2"; }

echo "source: $(redact "$SRC")"
echo "target: $(redact "$DST")"
[[ "$SRC" != "$DST" ]] || { echo "source and target are the same" >&2; exit 1; }

major="$("${PG_BIN}pg_dump" --version | grep -oE '[0-9]+' | head -1)"
[[ "$major" -ge 18 ]] || { echo "pg_dump $major is older than the server (18); set PG_BIN" >&2; exit 1; }

src_docs="$(q "$SRC" 'select count(*) from documents')"
src_chunks="$(q "$SRC" 'select count(*) from chunks')"
src_missing="$(q "$SRC" 'select count(*) from chunks where embedding is null')"
echo "source rows: documents=$src_docs chunks=$src_chunks (without embedding: $src_missing)"
[[ "$src_chunks" -gt 0 ]] || { echo "source has no chunks; run make ingest first" >&2; exit 1; }

echo "applying schema on target"
(cd "$ROOT/backend" && DATABASE_URL="$DST" uv run --locked python -m niyam.db.migrate)

dst_chunks="$(q "$DST" 'select count(*) from chunks')"
if [[ "$dst_chunks" -gt 0 && "$REPLACE" != "--replace" ]]; then
  echo "target already has $dst_chunks chunks; re-run with --replace to overwrite" >&2
  exit 1
fi

mkdir -p "$ROOT/data/cache/backups"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dump="$ROOT/data/cache/backups/corpus_${stamp}.dump"
if [[ "$dst_chunks" -gt 0 ]]; then
  echo "backing up current target corpus first (rollback artifact)"
  "${PG_BIN}pg_dump" "$DST" --format=custom --data-only --no-owner --no-acl \
    --table=documents --table=chunks --table=chunks_id_seq --file="$ROOT/data/cache/backups/target_before_${stamp}.dump"
fi

echo "dumping source -> $dump"
"${PG_BIN}pg_dump" "$SRC" --format=custom --compress=6 --data-only --no-owner --no-acl \
  --table=documents --table=chunks --table=chunks_id_seq --file="$dump"
ls -lh "$dump"

if [[ "$REPLACE" == "--replace" ]]; then
  echo "truncating target documents/chunks (query_log untouched)"
  q "$DST" 'truncate chunks, documents restart identity'
fi

echo "restoring into target (single transaction)"
"${PG_BIN}pg_restore" --dbname="$DST" --data-only --no-owner --no-acl --single-transaction \
  --exit-on-error "$dump"
q "$DST" 'analyze documents; analyze chunks' >/dev/null

# Fingerprint: counts plus an md5 over (chunk id, embedding) for every chunk, in id order.
fingerprint() {
  local docs chunks md5
  docs="$(q "$1" 'select count(*) from documents')"
  chunks="$(q "$1" 'select count(*) from chunks')"
  md5="$(q "$1" "select md5(string_agg(id::text || ':' || md5(embedding::text), ',' order by id)) from chunks")"
  [[ -n "$md5" ]] || { echo "could not fingerprint $(redact "$1")" >&2; exit 1; }
  echo "documents=$docs chunks=$chunks embeddings_md5=$md5"
}
src_fp="$(fingerprint "$SRC")"
dst_fp="$(fingerprint "$DST")"
printf 'source %s\ntarget %s\n' "$src_fp" "$dst_fp" | tee "$ROOT/data/cache/backups/corpus_${stamp}.verify"
[[ "$src_fp" == "$dst_fp" ]] || { echo "MISMATCH between source and target" >&2; exit 1; }
echo "OK: target matches source. Restart the API so it rebuilds BM25 (fly machine restart / fly deploy)."
