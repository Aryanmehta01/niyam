#!/usr/bin/env bash
# Build the seed mini-corpus used by CI (eval.yml, ci.yml image smoke): a deliberate, small,
# reproducible subset of the evaluated corpus.
#
#   scripts/build_seed.sh [SOURCE_DATABASE_URL]     # default postgresql://localhost:5432/niyam
#   (or: make seed-dump)
#
# Contents
#   * every document cited by evals/golden/golden_v1.jsonl (gold.document_id), whatever its status
#   * distractors: documents that are not gold, not superseded (no meta.superseded_by) and have
#     1..DISTRACTOR_MAX_CHUNKS chunks, ordered by md5(id || ':' || SEED) within each source type and
#     taken by fixed per-type quotas. Same source + same SEED = same selection.
#   * their chunks with embeddings, chunk ids preserved; query_log is never copied.
#
# The source database is only read: every source connection runs with
# default_transaction_read_only=on. Rows are copied into a temporary database (schema from
# niyam.db.migrate), which is dumped to evals/seed/mini_corpus.dump and then dropped.
# evals/seed/manifest.json records what was selected and how.
set -euo pipefail

SRC="${1:-${SEED_SOURCE_URL:-postgresql://localhost:5432/niyam}}"
SEED="${SEED:-niyam-seed-v1}"
DISTRACTOR_MAX_CHUNKS="${DISTRACTOR_MAX_CHUNKS:-80}"
# Per-type distractor quotas (sum 60).
Q_MD="${Q_MD:-24}" Q_NOTIF="${Q_NOTIF:-20}" Q_FAQ="${Q_FAQ:-14}" Q_MC="${Q_MC:-2}"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GOLDEN="$ROOT/evals/golden/golden_v1.jsonl"
OUT_DIR="$ROOT/evals/seed"
OUT="$OUT_DIR/mini_corpus.dump"
PG_BIN="${PG_BIN:-$( [ -d /opt/homebrew/opt/postgresql@18/bin ] && echo /opt/homebrew/opt/postgresql@18/bin/ || echo '')}"

# Temporary database on the same server as the source.
base="${SRC%/*}"
TMP_DB="niyam_seed_build_$$"
TMP="$base/$TMP_DB"

src() { PGOPTIONS='-c default_transaction_read_only=on' "${PG_BIN}psql" "$SRC" -X -v ON_ERROR_STOP=1 "$@"; }
tmp() { "${PG_BIN}psql" "$TMP" -X -v ON_ERROR_STOP=1 "$@"; }
admin() { "${PG_BIN}psql" "$base/postgres" -X -v ON_ERROR_STOP=1 -qc "$1"; }
cleanup() { admin "DROP DATABASE IF EXISTS $TMP_DB" || true; }
trap cleanup EXIT

[[ -f "$GOLDEN" ]] || { echo "missing $GOLDEN" >&2; exit 1; }
gold_ids="$(python3 -c 'import json,sys; print(",".join(sorted({g["document_id"] for l in open(sys.argv[1]) if l.strip() for g in json.loads(l).get("gold", [])})))' "$GOLDEN")"
n_gold="$(tr ',' '\n' <<<"$gold_ids" | grep -c .)"
echo "golden documents: $n_gold"

missing="$(src -Atc "select string_agg(g, ',') from unnest('{$gold_ids}'::text[]) g where not exists (select 1 from documents d where d.id = g)")"
[[ -z "$missing" ]] || { echo "golden documents missing from the source database: $missing" >&2; exit 1; }

distractor_ids="$(src -Atc "
  with eligible as (
    select id, source_type,
           row_number() over (partition by source_type order by md5(id || ':' || '$SEED')) as rn
    from documents
    where id <> all('{$gold_ids}'::text[])
      and not (meta ? 'superseded_by')
      and n_chunks between 1 and $DISTRACTOR_MAX_CHUNKS
  )
  select string_agg(id, ',' order by source_type, rn) from eligible
  where (source_type = 'master_direction' and rn <= $Q_MD)
     or (source_type = 'notification'     and rn <= $Q_NOTIF)
     or (source_type = 'faq'              and rn <= $Q_FAQ)
     or (source_type = 'master_circular'  and rn <= $Q_MC)")"
all_ids="$gold_ids,$distractor_ids"
echo "distractors: $(tr ',' '\n' <<<"$distractor_ids" | grep -c .)"

admin "CREATE DATABASE $TMP_DB"
(cd "$ROOT/backend" && DATABASE_URL="$TMP" uv run --locked python -m niyam.db.migrate >/dev/null)

# Copy every non-generated column (chunks.tsv is GENERATED and recomputed on insert).
cols() { src -Atc "select string_agg(quote_ident(column_name), ',' order by ordinal_position)
                    from information_schema.columns
                    where table_schema = 'public' and table_name = '$1' and is_generated = 'NEVER'"; }
doc_cols="$(cols documents)"
chunk_cols="$(cols chunks)"
src -c "\\copy (select $doc_cols from documents where id = any('{$all_ids}'::text[]) order by id) to stdout" \
  | tmp -c "\\copy documents ($doc_cols) from stdin"
src -c "\\copy (select $chunk_cols from chunks where document_id = any('{$all_ids}'::text[]) order by id) to stdout" \
  | tmp -c "\\copy chunks ($chunk_cols) from stdin"
tmp -qc "select setval('chunks_id_seq', (select max(id) from chunks)); analyze documents; analyze chunks" >/dev/null

stats="$(tmp -Atc "select json_build_object(
  'documents', (select count(*) from documents),
  'chunks', (select count(*) from chunks),
  'chunks_without_embedding', (select count(*) from chunks where embedding is null),
  'by_source_type', (select json_object_agg(source_type, n) from (select source_type, count(*) n from documents group by 1) s))")"
echo "seed: $stats"

mkdir -p "$OUT_DIR"
"${PG_BIN}pg_dump" "$TMP" --format=custom --compress=9 --data-only --no-owner --no-acl \
  --table=documents --table=chunks --table=chunks_id_seq --file="$OUT"
size="$(wc -c <"$OUT" | tr -d ' ')"
sha="$(shasum -a 256 "$OUT" | cut -d' ' -f1)"

python3 - "$OUT_DIR/manifest.json" "$stats" "$gold_ids" "$distractor_ids" "$SEED" "$DISTRACTOR_MAX_CHUNKS" \
  "$Q_MD,$Q_NOTIF,$Q_FAQ,$Q_MC" "$size" "$sha" <<'PY'
import datetime, json, sys
out, stats, gold, distractors, seed, max_chunks, quotas, size, sha = sys.argv[1:]
md, notif, faq, mc = (int(x) for x in quotas.split(","))
json.dump({
    "description": "Seed corpus for CI: all golden-set documents plus deterministic distractors. "
                   "Numbers measured on it are NOT headline numbers.",
    "created_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
    "golden": "evals/golden/golden_v1.jsonl",
    "selection": {"seed": seed, "order": "md5(id || ':' || seed) within source_type",
                  "distractor_filter": f"not gold, not superseded, 1..{max_chunks} chunks",
                  "quotas": {"master_direction": md, "notification": notif, "faq": faq, "master_circular": mc}},
    **json.loads(stats),
    "gold_document_ids": gold.split(","),
    "distractor_document_ids": distractors.split(","),
    "dump": {"file": "mini_corpus.dump", "format": "pg_dump custom, data only, compress=9",
             "bytes": int(size), "sha256": sha},
}, open(out, "w"), indent=2)
PY
echo "wrote $OUT ($(du -h "$OUT" | cut -f1)) and $OUT_DIR/manifest.json"
