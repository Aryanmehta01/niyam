#!/usr/bin/env bash
# Contract smoke test for a running Niyam API (SPEC.md section 6).
#
#   scripts/smoke.sh [BASE_URL]            # default http://localhost:8000
#
# Checks, failing loudly (exit 1) on the first contract violation:
#   1. GET  /api/health   200, required keys, corpus non-empty
#   2. POST /api/search   200, {config, stages, results, timings_ms}, Hit shape, ranks ascending
#   3. POST /api/ask      text/event-stream; events in order stage+ -> context -> token* -> final;
#                         no `error` event; Answer shape; citations point into the context
#   4. (optional) CORS    preflight from $SMOKE_ORIGIN is allowed
#
# Environment:
#   SMOKE_QUESTION         question to ask (default: a KYC question that the RBI corpus answers)
#   SMOKE_CONFIG           retrieval config (default hybrid_rerank)
#   SMOKE_ALLOW_EMPTY=1    do not fail when the corpus is empty (fresh stack before ingest; skips 2-3)
#   SMOKE_REQUIRE_ANSWER=1 fail if the answer abstained (default: abstaining is valid, but reported)
#   SMOKE_ORIGIN           e.g. https://niyam.vercel.app, to check the CORS allow-list
#   SMOKE_TIMEOUT          seconds for /api/ask (default 120; free-tier LLMs can be slow)
#
# Requires: bash, curl, python3 (standard library only).
set -euo pipefail

BASE_URL="${1:-${BASE_URL:-http://localhost:8000}}"
BASE_URL="${BASE_URL%/}"
QUESTION="${SMOKE_QUESTION:-What are the customer due diligence requirements for opening a small account?}"
CONFIG="${SMOKE_CONFIG:-hybrid_rerank}"
TIMEOUT="${SMOKE_TIMEOUT:-120}"

for bin in curl python3; do
  command -v "$bin" >/dev/null || { echo "smoke: '$bin' is required" >&2; exit 2; }
done

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

red() { printf '\033[31m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
fail() { red "FAIL: $*" >&2; exit 1; }

# request METHOD PATH OUTFILE [JSON_BODY] -> prints the HTTP status; headers in OUTFILE.headers
request() {
  local method="$1" path="$2" out="$3" body="${4:-}"
  local args=(-sS -X "$method" -o "$out" -D "$out.headers" -w '%{http_code}' --max-time 30
              -H 'Accept: application/json')
  if [[ -n "$body" ]]; then args+=(-H 'Content-Type: application/json' --data "$body"); fi
  curl "${args[@]}" "$BASE_URL$path" || fail "$method $path: connection failed ($BASE_URL unreachable?)"
}

json_body() {  # safe JSON encoding of the question/config without jq; $1 = extra fields as JSON
  local extra="${1:-}"
  [[ -n "$extra" ]] || extra='{}'
  python3 -c 'import json,sys; print(json.dumps({"question": sys.argv[1], "config": sys.argv[2], **json.loads(sys.argv[3])}))' \
    "$QUESTION" "$CONFIG" "$extra"
}

echo "smoke: $BASE_URL (config=$CONFIG)"

# --- 1. health --------------------------------------------------------------------------------
code="$(request GET /api/health "$tmp/health.json")"
[[ "$code" == 200 ]] || fail "GET /api/health returned HTTP $code: $(head -c 500 "$tmp/health.json")"
status=0
python3 - "$tmp/health.json" "${SMOKE_ALLOW_EMPTY:-0}" <<'PY' || status=$?
import json, sys
path, allow_empty = sys.argv[1], sys.argv[2] == "1"
def fail(msg):
    print(f"\033[31mFAIL: /api/health {msg}\033[0m", file=sys.stderr); sys.exit(1)
try:
    h = json.load(open(path))
except ValueError as e:
    fail(f"is not JSON: {e}")
for k in ("status", "version", "documents", "chunks", "models", "index_built_at"):
    if k not in h: fail(f"missing key {k!r}; got {sorted(h)}")
if not isinstance(h["models"], dict): fail("models is not an object")
for k in ("embedding", "reranker", "llm"):
    if k not in h["models"]: fail(f"models missing {k!r}")
for k in ("documents", "chunks"):
    if not isinstance(h[k], int) or h[k] < 0: fail(f"{k} must be a non-negative int, got {h[k]!r}")
if (h["documents"] == 0 or h["chunks"] == 0) and not allow_empty:
    fail(f"corpus is empty (documents={h['documents']}, chunks={h['chunks']}); run ingest or set SMOKE_ALLOW_EMPTY=1")
print(f"ok   health: status={h['status']} version={h['version']} documents={h['documents']} "
      f"chunks={h['chunks']} index_built_at={h['index_built_at']}")
if h["documents"] == 0:
    sys.exit(3)  # empty corpus, allowed: tell the shell to skip search/ask
PY
if [[ $status -eq 3 ]]; then green "PASS (health only; corpus empty, SMOKE_ALLOW_EMPTY=1)"; exit 0; fi
[[ $status -eq 0 ]] || exit 1

# --- 1b. corpus stats + eval runs (read-only, cheap) ------------------------------------------
code="$(request GET /api/corpus/stats "$tmp/stats.json")"
[[ "$code" == 200 ]] || fail "GET /api/corpus/stats returned HTTP $code: $(head -c 300 "$tmp/stats.json")"
code="$(request GET /api/evals/runs "$tmp/runs.json")"
[[ "$code" == 200 ]] || fail "GET /api/evals/runs returned HTTP $code: $(head -c 300 "$tmp/runs.json")"
python3 - "$tmp/health.json" "$tmp/stats.json" "$tmp/runs.json" <<'PY'
import json, sys
h, s, runs = (json.load(open(p)) for p in sys.argv[1:4])
def fail(msg):
    print(f"\033[31mFAIL: {msg}\033[0m", file=sys.stderr); sys.exit(1)
for k in ("documents", "chunks"):
    if s.get(k) != h[k]:
        fail(f"/api/corpus/stats {k}={s.get(k)!r} disagrees with /api/health {k}={h[k]!r}")
if not isinstance(runs, list): fail("/api/evals/runs is not a list")
print(f"ok   stats: documents={s['documents']} chunks={s['chunks']} (matches health); eval runs listed: {len(runs)}")
PY

# --- 2. search --------------------------------------------------------------------------------
code="$(request POST /api/search "$tmp/search.json" "$(json_body '{"top_k": 5}')")"
[[ "$code" == 200 ]] || fail "POST /api/search returned HTTP $code: $(head -c 500 "$tmp/search.json")"
python3 - "$tmp/search.json" "$CONFIG" <<'PY'
import json, sys
path, config = sys.argv[1], sys.argv[2]
def fail(msg):
    print(f"\033[31mFAIL: /api/search {msg}\033[0m", file=sys.stderr); sys.exit(1)
try:
    r = json.load(open(path))
except ValueError as e:
    fail(f"is not JSON: {e}")
for k in ("config", "stages", "results", "timings_ms"):
    if k not in r: fail(f"missing key {k!r}; got {sorted(r)}")
if r["config"] != config: fail(f"config echoed as {r['config']!r}, requested {config!r}")
if not isinstance(r["stages"], dict): fail("stages is not an object")
unknown = set(r["stages"]) - {"bm25", "dense", "fused", "reranked"}
if unknown: fail(f"unknown stage names {sorted(unknown)}")
expected = {"dense": {"dense"}, "bm25": {"bm25"}, "hybrid": {"bm25", "dense", "fused"},
            "hybrid_rerank": {"bm25", "dense", "fused", "reranked"}}.get(config)
if expected and not expected <= set(r["stages"]):
    fail(f"config {config} should report stages {sorted(expected)}, got {sorted(r['stages'])}")
res = r["results"]
if not isinstance(res, list) or not res: fail("results is empty for a question the corpus answers")
if len(res) > 5: fail(f"top_k=5 requested, got {len(res)} results")
hit_keys = ("chunk_id", "document_id", "title", "source_type", "url", "heading_path", "text", "score", "rank")
# Nullable in SPEC's Hit type; an absent key (instead of null) is reported but does not fail.
nullable_keys = ("department", "issued_on", "ranks")
absent: set[str] = set()
for i, h in enumerate(res):
    missing = [k for k in hit_keys if k not in h]
    if missing: fail(f"results[{i}] missing {missing}")
    absent |= {k for k in nullable_keys if k not in h}
    if not isinstance(h["heading_path"], list): fail(f"results[{i}].heading_path is not a list")
    if not h["text"]: fail(f"results[{i}].text is empty")
ranks = [h["rank"] for h in res]
if ranks != sorted(ranks): fail(f"results not ordered by rank: {ranks}")
if not isinstance(r["timings_ms"], dict): fail("timings_ms is not an object")
if absent:
    print(f"warn search: nullable Hit keys omitted instead of null: {sorted(absent)}")
print(f"ok   search: {len(res)} results, stages={sorted(r['stages'])}, top={res[0]['title'][:60]!r}, "
      f"timings_ms={r['timings_ms']}")
PY

# --- 3. ask (SSE) -----------------------------------------------------------------------------
code="$(curl -sS -N -X POST "$BASE_URL/api/ask" \
  -H 'Content-Type: application/json' -H 'Accept: text/event-stream' \
  --data "$(json_body)" --max-time "$TIMEOUT" \
  -o "$tmp/ask.sse" -D "$tmp/ask.headers" -w '%{http_code}')" \
  || fail "POST /api/ask: stream failed or exceeded ${TIMEOUT}s"
[[ "$code" == 200 ]] || fail "POST /api/ask returned HTTP $code: $(head -c 500 "$tmp/ask.sse")"
grep -qi '^content-type: *text/event-stream' "$tmp/ask.headers" \
  || fail "POST /api/ask content-type is not text/event-stream: $(grep -i '^content-type' "$tmp/ask.headers")"
python3 - "$tmp/ask.sse" "$CONFIG" "${SMOKE_REQUIRE_ANSWER:-0}" <<'PY'
import json, re, sys
path, config, require_answer = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
def fail(msg):
    print(f"\033[31mFAIL: /api/ask {msg}\033[0m", file=sys.stderr); sys.exit(1)

# Minimal SSE parser (WHATWG rules: blank line ends an event, multiple data lines join with \n).
events, name, data = [], None, []
for raw in open(path, encoding="utf-8").read().replace("\r\n", "\n").split("\n") + [""]:
    if raw == "":
        if data or name:
            events.append((name or "message", "\n".join(data)))
        name, data = None, []
    elif raw.startswith(":"):
        continue  # comment / keep-alive ping
    else:
        field, _, value = raw.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event": name = value
        elif field == "data": data.append(value)

if not events: fail("stream contained no events")
parsed = []
for i, (ev, payload) in enumerate(events):
    try:
        parsed.append((ev, json.loads(payload)))
    except ValueError:
        fail(f"event #{i} ({ev}) data is not JSON: {payload[:200]!r}")
names = [e for e, _ in parsed]
for ev, d in parsed:
    if ev == "error": fail(f"server sent an error event: {d}")
allowed = {"stage", "context", "token", "final", "error"}
if set(names) - allowed: fail(f"unknown event names {sorted(set(names) - allowed)}")
# Order: stage+ context token* final  (final must be last and appear exactly once)
order = "".join({"stage": "s", "context": "c", "token": "t", "final": "f"}[n] for n in names)
if not re.fullmatch(r"s+ct*f", order):
    fail(f"event order violates stage+ -> context -> token* -> final; got {names[:12]}{'...' if len(names) > 12 else ''}")
for ev, d in parsed:
    if ev == "stage":
        for k in ("name", "hits", "ms"):
            if k not in d: fail(f"stage event missing {k!r}")
        if d["name"] not in ("bm25", "dense", "fused", "reranked"): fail(f"bad stage name {d['name']!r}")
        for h in d["hits"]:
            for k in ("chunk_id", "document_id", "title", "heading_path", "score", "rank"):
                if k not in h: fail(f"HitLite in stage {d['name']} missing {k!r}")
    if ev == "token" and "text" not in d: fail("token event missing 'text'")
context = next(d for ev, d in parsed if ev == "context")
if "chunks" not in context or not context["chunks"]: fail("context event has no chunks")
ctx_ids = {c["chunk_id"] for c in context["chunks"]}
a = parsed[-1][1]
for k in ("question", "config", "abstained", "answer_markdown", "citations", "context_chunk_ids",
          "timings_ms", "model", "usage"):
    if k not in a: fail(f"final Answer missing {k!r}; got {sorted(a)}")
if a["config"] != config: fail(f"final.config {a['config']!r} != requested {config!r}")
for k in ("input_tokens", "output_tokens"):
    if k not in a["usage"]: fail(f"usage missing {k!r}")
if set(a["context_chunk_ids"]) - ctx_ids:
    fail("final.context_chunk_ids contains ids that were not in the context event")
if a["abstained"]:
    reason = a.get("abstain_reason")
    if not reason: fail("abstained=true but abstain_reason is empty")
    if a["citations"]: fail("abstained answer must not carry citations")
    msg = f"ok   ask: ABSTAINED (reason={reason}), {names.count('stage')} stages, {len(ctx_ids)} context chunks"
    if require_answer: fail(msg.replace("ok   ", "") + " and SMOKE_REQUIRE_ANSWER=1")
    print(msg); sys.exit(0)
if not a["answer_markdown"].strip(): fail("answered but answer_markdown is empty")
if not a["citations"]: fail("answered without citations (spec: every factual sentence is cited)")
for i, c in enumerate(a["citations"]):
    for k in ("marker", "chunk_id", "document_id", "title", "heading_path", "quote", "url", "issued_on"):
        if k not in c: fail(f"citations[{i}] missing {k!r}")
    if c["chunk_id"] not in ctx_ids: fail(f"citations[{i}] cites chunk {c['chunk_id']} that is not in the context")
    if f"[{c['marker']}]" not in a["answer_markdown"] and str(c["marker"]) not in a["answer_markdown"]:
        fail(f"citation marker {c['marker']!r} does not appear in answer_markdown")
streamed = "".join(d["text"] for ev, d in parsed if ev == "token")
print(f"ok   ask: answered with {len(a['citations'])} citations, {names.count('token')} tokens "
      f"({len(streamed)} chars streamed), model={a['model']}, timings_ms={a['timings_ms']}")
PY

# --- 4. CORS (optional) -----------------------------------------------------------------------
if [[ -n "${SMOKE_ORIGIN:-}" ]]; then
  allow="$(curl -sS -o /dev/null -D - -X OPTIONS "$BASE_URL/api/ask" --max-time 15 \
    -H "Origin: $SMOKE_ORIGIN" -H 'Access-Control-Request-Method: POST' \
    -H 'Access-Control-Request-Headers: content-type' \
    | tr -d '\r' | awk -F': ' 'tolower($1)=="access-control-allow-origin"{print $2}')"
  [[ "$allow" == "$SMOKE_ORIGIN" || "$allow" == "*" ]] \
    || fail "CORS: preflight from $SMOKE_ORIGIN not allowed (Access-Control-Allow-Origin='${allow}')"
  echo "ok   cors: $SMOKE_ORIGIN allowed"
fi

green "PASS: $BASE_URL honours the health/search/ask contract"
