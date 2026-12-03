# Retrieval, generation and LLM: the Python interface

This is the stable interface other packages (evals, ingest) import. Signatures here do not change
without a note to the manager session. Everything is `async`; call it inside one `asyncio.run(...)`.

## Retrieval

```python
from niyam.retrieval.pipeline import retrieve, close_retrieval, Filters, RetrievalResult

result: RetrievalResult = await retrieve(
    question,  # str
    config="hybrid_rerank",  # "dense" | "bm25" | "hybrid" | "hybrid_rerank"; None = settings.default_config
    top_k=8,  # None = settings.context_top_k
    filters=None,  # Filters | dict | None
    dedupe=True,  # drop near-identical chunks from the final list
    max_per_document=None,  # None = settings.max_chunks_per_document; 0 = no cap
    twin_cap=None,  # None = CONTEXT_TWIN_CAP (2); 0 = off. Ignored when dedupe=False
    include_superseded=None,  # True = also search old versions (documents.meta has superseded_by)
    rerank_top_n=None,  # None = settings.rerank_top_n (30); candidates given to the cross-encoder
)
await close_retrieval()  # once, at the end of the process (closes the DB pool)
```

- The first call initialises everything lazily (opens the DB pool if it is not open, loads the embedding
  model and the reranker, loads or rebuilds the BM25 index). `await init_retrieval()` does it explicitly.
- **For ranking metrics** (recall@10, MRR, nDCG) call with `top_k=10, dedupe=False, max_per_document=0`
  so the list is the raw ranking of the final stage. The defaults give the answer context instead
  (top 8, de-duplicated, at most 5 chunks per document, at most 2 copies of one provision).
  `dedupe=False` switches off both near-duplicate removal and the twin cap, so `results` is exactly
  the head of the final stage. A test pins this.
- **Superseded versions are excluded by default in every arm**, including in that eval call. A
  document is superseded when ingest set `documents.meta.superseded_by`. This covers same-title
  versions only; a later notification that changes a rule in an older, differently titled document
  is not detected, and is left to the prompt (later date wins, the earlier one is named).
- Hits are `RetrievedHit`, a `niyam.types.Hit` subclass with `entity` and `superseded_by`. If
  `Hit` gains those fields in `types.py`, the subclass can go.

```python
@dataclass(slots=True)
class Filters:
    source_type: str | list[str] | None = None  # master_direction | master_circular | notification | faq
    department: str | list[str] | None = None  # exact match on documents.department (case-insensitive)
    issued_from: date | None = None  # inclusive
    issued_to: date | None = None  # inclusive
    entity: str | list[str] | None = None  # documents.meta->>'entity', case-insensitive;
    # a document with no entity applies to everyone and always passes
    include_superseded: bool = False  # same switch as the retrieve() argument


# a dict with the same keys (ISO date strings allowed) is accepted wherever Filters is.


@dataclass(slots=True)
class RetrievalResult:
    question: str
    config: str
    results: list[Hit]  # final list, rank 1..top_k (niyam.types.Hit)
    stages: dict[str, list[Hit]]  # keys among "bm25", "dense", "fused", "reranked"; only stages that ran
    timings_ms: dict[
        str, float
    ]  # "embed", "bm25", "dense", "fuse", "rerank", "hydrate", "total" (only stages that ran, plus total)
    top_score: (
        float | None
    )  # score of the best hit of the final stage, before de-dup (None if nothing was retrieved)
    top_rerank_score: (
        float | None
    )  # raw cross-encoder logit of the best reranked hit; None unless config == "hybrid_rerank"
    filters: Filters

    def to_dict(self) -> dict: ...  # JSON-ready, same shape as POST /api/search
```

`Hit.score` is the score of the stage the list belongs to: BM25 score, cosine similarity (0..1),
RRF score, or cross-encoder logit. `Hit.rank` is 1-based within that list. `Hit.ranks` maps each
stage the chunk appeared in to its rank there, e.g. `{"bm25": 4, "dense": 11, "fused": 3, "reranked": 1}`.

Stage sizes: `bm25` and `dense` hold up to `settings.arm_top_k` (50) hits; `fused` holds the full RRF
list (up to 100); `reranked` holds `settings.rerank_top_n` (30).

## Answers

```python
from niyam.generation.answer import answer, Answer

ans: Answer = await answer(
    question,
    config=None,  # as for retrieve()
    filters=None,
    top_k=None,  # context size; None = settings.context_top_k
    llm=None,  # an LLM (see below); None = get_llm() from settings
    abstain_threshold=None,  # None = resolved threshold (see "Abstention"); float("-inf") disables the score gate
)
```

```python
@dataclass(slots=True)
class Citation:
    marker: int
    chunk_id: int
    document_id: str
    title: str
    heading_path: list[str]
    quote: str
    url: str
    issued_on: date | None


@dataclass(slots=True)
class Answer:
    question: str
    config: str
    abstained: bool
    abstain_reason: str | None  # see below
    answer_markdown: str  # Markdown with [1]-style markers; the fixed "Not found..." sentence when abstained
    citations: list[Citation]  # verified only, renumbered 1..n in order of first use
    context_chunk_ids: list[int]
    timings_ms: dict[
        str, float
    ]  # always has bm25, dense, fuse, rerank, generate, total (0.0 for a stage that did not run)
    model: str
    usage: dict[str, int]  # {"input_tokens", "output_tokens"}
    context: list[Hit]  # the chunks the model saw (not in the HTTP Answer; for evals/Ragas)
    retrieval: RetrievalResult | None  # full retrieval result behind this answer (not in the HTTP Answer)
    top_score: float | None  # the score the abstention gate looked at (rerank logit), if any
    raw_answer: str | None  # model answer before citation verification (not in the HTTP Answer)

    def to_dict(self) -> dict: ...  # exactly the HTTP `Answer` shape of SPEC §6
```

`abstain_reason` values (stable strings):

| value | meaning |
|---|---|
| `no_results` | retrieval returned nothing (empty corpus, or filters excluded everything); the LLM is not called |
| `low_retrieval_confidence` | the score gate fired; the LLM is not called |
| `not_answerable` | the model said the context does not contain the answer |
| `no_verified_citations` | the model answered, but no quote could be found in the chunk it cited |
| `llm_unavailable` | **an outage, not a judgement**: missing key, quota, timeout or retries exhausted. The context is still returned. Eval runners should stop on it rather than count an abstention |
| `model_output_invalid` | the model replied, but not with parseable JSON (or it refused) |

### Abstention threshold (hook for the evals owner)

The gate applies only when a reranker ran (`hybrid_rerank`): abstain when
`RetrievalResult.top_rerank_score < threshold`. The score is the **raw cross-encoder logit**
(not a sigmoid), for the model named in `settings.reranker_model`. Resolution order:

1. `ABSTAIN_THRESHOLD` in the environment / `.env` (`settings.abstain_threshold`), if set;
2. `evals/runs/calibration.json`, written by the evals owner:
   `{"abstain_threshold": <float>, "reranker_model": "<id>", "run_id": "<run id>", ...anything else}`.
   It is ignored (with a warning) when `reranker_model` is present and differs from the configured one;
3. an uncalibrated built-in fallback (`niyam.generation.abstain.FALLBACK_THRESHOLD`).

`niyam.generation.abstain.resolve_threshold() -> (value, source)` where source is `"env" | "calibrated" | "fallback"`;
`/api/health` reports both. To calibrate, run `answer(..., abstain_threshold=float("-inf"))` and sweep
over `Answer.top_score`.

## LLM (shared by generation and by the eval judge)

```python
from niyam.generation.llm import get_llm, LLM, LLMResponse, LLMUnavailable

llm = get_llm(provider=None, model=None, cache=False)
# provider: "gemini" | "anthropic" | "fake"; None = settings.llm_provider
# model: None = settings.llm_model or the provider default
# cache=True: on-disk response cache under data/cache/llm keyed by (provider, model, prompt hash) — use it in evals

resp: LLMResponse = await llm.complete(
    prompt,  # str
    system=None,  # str | None
    json_schema=None,  # dict (JSON Schema) -> the model must return JSON matching it; resp.text is that JSON
    temperature=0.0,
    max_output_tokens=2048,
)
resp.text
resp.input_tokens
resp.output_tokens
resp.model
resp.cached

async for item in llm.stream(
    prompt, system=..., json_schema=...
):  # yields str deltas, then one final LLMResponse
    ...
```

Every provider call goes through one process-wide rate limiter (`settings.llm_rpm`), a per-attempt
timeout (`settings.llm_timeout_s`) and retry with backoff on 429/5xx/network errors (4 attempts; a
daily-quota 429 is not retried). A missing key, exhausted retries or a timeout raise `LLMUnavailable`;
a refusal or an empty reply raises `LLMError`. For the judge use
`get_llm(model=settings.judge_model or None, cache=True)`.

### Default model, and why (decided 2026-12-03)

Default for `LLM_PROVIDER=gemini`: **`gemini-3.5-flash-lite`** (`niyam.generation.llm.DEFAULT_MODELS`);
`LLM_MODEL` overrides it. Thinking is set to the lowest level each family accepts
(`gemini_thinking_config`): `minimal` for Gemini 3.x Flash/Flash-Lite, `low` for `gemini-3.8-flash`
and `gemini-4-*` (they cannot go lower), budget 0 for `gemini-2.5-flash*`.

What the choice rests on:

- **Docs** (aistudio.google.com/docs/pricing and /docs/models, read 2026-12-03): free of charge are
  `gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`,
  `gemini-3.1-flash-lite`, `gemini-2.5-flash-lite` (limited) and `gemini-3-flash-preview`. The models
  page recommends Hydrogen and 3.5 Flash-Lite for new projects. `gemini-2.5-flash` / `-pro` are
  deprecated; the other `gemini-4-*` ids and `gemini-3.1-pro-preview` are paid only.
- **Free-tier limits are not published per model.** The rate-limits page says they are shown per
  project in AI Studio (https://aistudio.google.com/rate-limit); RPD resets at midnight Pacific.
  Read the real RPM/RPD there and set `LLM_RPM` to match (the shipped default is 10).
- **A live check with this project's key** (six `/api/ask`-style calls on the synthetic seed corpus,
  plus three one-word prompts): `gemini-3.5-flash-lite` answered both questions in about 1.2 s of
  generation, with a correct, verified citation on the answerable one and `answerable=false` on the
  on-topic but unsupported one. `gemini-3.6-flash` returned 504 DEADLINE_EXCEEDED (twice after 60 s,
  twice after 25 s on a one-word prompt) and `gemini-4-hydrogen` returned 503 "high demand" or timed
  out, so neither could be evaluated at all that night.

This is a small sample, enough to pick a default that works, not to rank answer quality. The eval
harness is the place to compare models properly (`LLM_MODEL=gemini-4-hydrogen` when it is reachable).

`LLM_PROVIDER=anthropic` (optional extra, `uv sync --extra anthropic`) defaults to `claude-opus-5-5`
at low effort with server-side refusal fallback; it has not been called live (no key on this machine).

### Streaming and what the tokens are

`/api/ask` streams the model's `answer` field as it is generated (the JSON is parsed incrementally,
`answerable` and `answer` come first in the schema). Those `token` events are provisional: citation
verification runs when the reply is complete, and the `final` event carries the authoritative text,
which may have lost sentences whose citations did not verify.

## For the ingest owner

```python
from niyam.retrieval.embedder import get_embedder      # shared fastembed model, loaded once
get_embedder().embed_passages(list_of_embed_text, batch_size=16) -> np.ndarray  # (n, 384) float32, L2-normalised, no prefix
get_embedder().embed_query(text) -> np.ndarray                                  # (384,), with the bge query prefix

from niyam.retrieval.lexical import build_bm25_index   # call at the end of `load`
await build_bm25_index()   # reads chunks.embed_text from the DB, persists under settings.index_dir / "bm25"
```

The API also rebuilds the BM25 index on start when the persisted one does not match the chunks table
(fingerprint of chunk count, max chunk id and each document's content hash, entity and
`superseded_by`). A running process re-checks the fingerprint every 30 s and rebuilds (about 3 s)
when it changed, so a metadata-only ingest stage needs no restart.

## Environment variables read here that are not in `niyam/config.py`

| variable | default | purpose |
|---|---|---|
| `NIYAM_ONNX_THREADS` | `min(4, CPU count)` | threads per ONNX session (embedder, reranker); set it in CPU-limited containers |
| `FASTEMBED_CACHE_PATH` | `<DATA_DIR>/cache/fastembed` | where the ONNX models are downloaded; bake or mount it in images to avoid a download at start |
| `CONTEXT_TWIN_CAP` | `2` | copies of one provision (from different documents) allowed in the answer context; `0` disables. Read from `Settings.context_twin_cap` if that field exists, else from the process environment (not from `.env`) |
| `NIYAM_TEST_BASE_URL` | `DATABASE_URL` | tests only: server on which the throw-away test databases are created |

## HTTP notes beyond SPEC §6

- `POST /api/search` accepts `stage_limit` (default 20, `null` = all): how many hits to return per
  intermediate stage. `results` is never truncated by it. `stage` events of `/api/ask` carry the top 20.
- `filters.entity` on `/api/search` and `/api/ask`: one value or a list from `GET /api/entities`
  (`{items: [{entity, documents}], without_entity}`); an unknown value is a 422.
- `include_superseded` (top level, default false) on `/api/search` and `/api/ask`.
- Hits always carry `entity` and `superseded_by` (`null` when absent), and `/api/search` keeps
  `null` fields such as `department`; only stages that did not run are left out. Documents (list, detail, and the `document`
  of a chunk) always carry both, plus `superseded_source` and
  `superseded_evidence`, `null` when absent. `pending_superseded_by` does not exclude a document.
- `GET /api/chunks/{id}`: `prev` / `next` are `{id, ordinal, heading_path, text}` or `null`.
- `GET /api/corpus/stats` is computed from the database (cached 5 minutes) with the keys ingest
  writes; `data/processed/corpus_stats.json` adds its extra fields when its document and chunk
  counts match the database. `computed_from` says which.
- `GET /api/evals/*` is served by `niyam.evals.store`; run JSON is passed through untouched.
- `GET /api/health` also returns `lexical_backend`, `llm_provider`, `llm_available` and
  `abstain_threshold: {value, source}`.
- Rate limiting keys on the connecting address. Behind a proxy, run uvicorn with `--proxy-headers
  --forwarded-allow-ips=<proxy>` or every user shares one bucket.

## Measured on the full corpus (2026-12-03)

823 documents, 19,367 chunks (mean 261 tokens), all embedded. Apple-silicon laptop, 8 GB RAM, 4 ONNX
threads, load average 2 to 4 during the runs. Models warm; no LLM in these numbers.

**Startup.** API start to ready: 0.84 s with the models cached on disk and the BM25 index persisted
(embedder load 0.47 s, reranker 0.11 s, index load 0.02 s, warm-up 0.1 s). Building the BM25 index
from the chunks table takes 2.6 s; that happens at ingest, or at API start when the persisted index
does not match the table.

**Memory (RSS).** 404 to 449 MB after warm-up; 666 to 679 MB after serving queries in all four
configs, peak 843 MB (the ONNX arenas grow with the first full rerank batches). The live API process
showed 320 MB right after start.

**Retrieval latency**, p50 / p95 in ms over 40 varied questions per config:

| config | bm25 | dense (embed + ANN) | hydrate | fuse | rerank | total |
|---|---|---|---|---|---|---|
| dense | - | 14.8 / 50.9 | 2.1 / 3.1 | - | - | 20.3 / 57.7 |
| bm25 | 0.3 / 0.4 | - | 3.1 / 3.8 | - | - | 6.1 / 10.8 |
| hybrid | 0.5 / 0.8 | 9.2 / 11.2 | 4.2 / 4.8 | 0.1 | - | 16.2 / 19.5 |
| hybrid_rerank, `RERANK_TOP_N=30` | 0.8 / 1.2 | 15.7 / 20.5 | 4.2 / 6.5 | 0.1 | 1142 / 1390 | 1165 / 1412 |
| hybrid_rerank, `RERANK_TOP_N=20` | 0.9 / 1.5 | 26.0 / 48.3 | 4.0 / 6.4 | 0.1 | 809 / 961 | 835 / 1016 |

The cross-encoder is the whole cost of `hybrid_rerank`: about 38 ms per passage. Going from 30 to 20
candidates saves about 330 ms at the median (29%). Whether it costs quality is for the eval to say.

**HNSW with a metadata filter** (20 questions, top 50, `ef_search=100`, compared with an exact scan):

| filter | chunks passing | returned | recall@50 vs exact (mean / min) | latency p50 / p95 ms |
|---|---|---|---|---|
| none | 19,367 | 50 | 0.969 / 0.82 | 15.6 / 36.6 |
| `source_type=faq` | 2,247 | 50 | 1.000 / 1.00 | 9.3 / 11.6 |
| `source_type=master_circular` | 132 | 50 | 0.999 / 0.98 | 1.5 / 2.5 |
| `issued_to=2015-12-31` | 673 | 50 | 1.000 / 1.00 | 3.5 / 5.4 |
| one department with a single document | 12 | 12 (all there are) | 1.000 / 1.00 | 1.2 / 1.7 |

Filtered queries never came back short, and were faster than unfiltered ones. Unfiltered recall of
0.97 against exact search is the HNSW approximation at `ef_search=100`; raising it trades latency
for recall (`EF_SEARCH_MIN` in `store.py`).

**End to end** (`/api/ask`, `hybrid_rerank`, `gemini-3.5-flash-lite`, 8 questions): generation
0.8 to 2.5 s, total 2.1 to 4.1 s for answered questions; 1.3 s when the score gate abstains without
calling the model.

### What the end-to-end check showed (8 real questions, 2026-12-03)

- Every citation shown was verbatim in the chunk it cites, and every cited chunk was in the context
  (5 answered questions, 8 citations).
- An off-topic question (capital gains tax) was stopped by the score gate (top rerank logit -4.3,
  threshold -3.0). A plausible but unsupported one (a penalty on a named bank) passed the gate
  (top logit 2.5) and the model declined it.
- **One false abstention**: "What loan to value ratio applies to loans against gold jewellery?" The
  LTV table of the Commercial Banks Credit Facilities Direction was in the context at rank 2, and
  the model still answered `answerable=false`. One example, not a rate; the eval's abstention
  precision on answerable questions is the number to watch, and the prompt's "merely on a related
  topic is not answerable" sentence is the first thing to revisit if it is high.
- **Entity-specific twins crowd the context.** The November 2025 consolidation issued the same
  provisions once per entity type (Commercial Banks, NBFCs, Payments Banks, RRBs, ...). For the KYC
  question, 7 of the 8 context chunks were the same paragraph from five such Directions. They are
  not removed as near-duplicates (the two cited chunks have a similarity of 83 against a threshold
  of 92, because the surrounding text differs), and they should not be merged blindly: the answer
  for a bank and for an NBFC can differ. The digital-lending question was answered from the AIFI and
  Urban Co-operative Bank Directions because those ranked first, not the Commercial Banks one.
  There is no way to ask for an entity today: `documents.meta->>'entity'` exists (345 of 823
  documents, almost all notifications, have none) but is not a filter.

## Context selection: twins (added 2026-12-03)

The same provision exists once per entity-specific Direction. Two chunks from different documents
are twins when at least 80% of the shorter one's word 3-grams occur in the other, the shorter is at
least half the longer, and the amounts, percentages and periods of one are a subset of the other's
(so "₹2 crore" against "₹10 crore", or two against three years, is never a twin). Walking the
ranking best-first, a chunk is skipped when `CONTEXT_TWIN_CAP` kept chunks are already its twins.
Nothing is merged, and raw rankings are untouched.

Effect on the KYC periodic-updation question: before, 7 of 8 context chunks were that paragraph
from five Directions; now three copies remain (NBFC, Commercial Banks, Payments Banks: the NBFC
wording is only 58 to 72% contained in the bank versions, below the threshold, deliberately
conservative) and the freed slots go to other chunks. With `entity="Commercial Banks"` the context
is the Commercial Banks Direction plus entity-less documents. The threshold was chosen from the
similarity distribution of cross-document pairs in 8 real result lists (clear mode at 0.9 to 1.0);
it has not been tuned against the golden set.

Checked live after the change (1 Gemini call): the hedging-threshold question answers USD 5 million
from the 2026-10-10 notification and names the 2024 notification and 2016 Master Direction as
stating USD 100 million. Those older documents are not marked superseded (different titles), so
this rests on the prompt rule, on one example.
