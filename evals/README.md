# Niyam evaluation harness

The code is in `backend/niyam/evals/` and the tests are `backend/tests/test_evals_*.py`. Run every
command from `backend/`. Answer metrics need the `evals` extra (`uv sync --extra evals`), which adds
Ragas. Retrieval-only runs don't need it.

| command | what it does |
|---|---|
| `uv run python -m niyam.evals lint [--golden P] [--draft] [--no-db]` | Validates the golden set. Checks the schema and that ids are unique. Checks that every gold passage occurs verbatim (whitespace-normalised) in its document in the DB. Checks that no question shares a run of more than 5 tokens with its passage. Checks the type distribution and that there are at least 12 unanswerable questions and at least 90 questions in total. Reads the review file if one exists. Exit code 1 on errors. |
| `uv run python -m niyam.evals run --configs dense,bm25,hybrid,hybrid_rerank [--answers] [--label L] [--headline] [--write-calibration]` | Runs the ablation. Writes `evals/runs/<UTC timestamp>_<label>.json` and a matching `.md`. |
| `... run --variant hybrid_rerank@top_n=20` (repeatable) | Adds a retrieval-only variant beside the standard configs. Keys: `top_n` (sets `RERANK_TOP_N`, the fused candidates given to the cross-encoder; keep it ≥ 10, the eval `top_k`), `arm_k` (`ARM_TOP_K`) and `rrf_k`. The override applies only to that variant's calls and is recorded in `settings.variants`. Variants never get answers. They appear as their own config, e.g. `hybrid_rerank@top_n=20`, with latency, so the latency/quality trade-off sits in the same table. |
| `uv run python -m niyam.evals calibrate [RUN_ID\|latest]` | Re-fits the abstention threshold from a saved run. Writes `evals/runs/<id>.calibration.json` (the curve) and `evals/runs/calibration.json` (what the API reads). |
| `uv run python -m niyam.evals diagnose RUN_ID [--config hybrid_rerank] [--json]` | Offline (DB only, no LLM). For each answerable question the config refused, it shows the abstain reason, whether the gold passage was in the generation context and at what rank (strict, and any document), its raw top-10 retrieval rank and the top rerank score. |
| `... run --answers --cache-only` | **Zero live LLM calls.** Generation and judge calls replay from the disk caches. The first miss stops the phase (run `partial`), so this is the dry check that a rerun resumes from cache. `--max-llm-calls N` caps *uncached judge* calls instead (0 = no cap). |
| `uv run python -m niyam.evals report [RUN_ID\|latest] [--output F]` | Prints the Markdown before/after tables for the README. |
| `uv run python -m niyam.evals mark RUN_ID` / `list` | Sets the headline run / lists runs. |
| `uv run python -m niyam.evals sample --n 140 --seed 7` | Writes golden-set authoring packets to `evals/golden/packets/`. See `golden/AUTHORING.md`. |
| `uv run python -m niyam.evals grep "phrase"` | Searches the corpus. Used to confirm that an "unanswerable" question really is unanswerable. |
| `uv run python -m niyam.evals smoke` | Makes 4 live judge calls on canned inputs to check the Ragas and Gemini wiring. They are cached, so later runs of `smoke` are free. |
| `uv run python -m niyam.evals run --fake --answers --out-dir /tmp/x` | Offline end-to-end demo on a fictional corpus with a fake retriever and a fake judge. Its output is **sample data**: it is labelled `fake: true`, and it is never allowed to become the headline run or to write `calibration.json`. |

## Definitions

- **Relevance.** Gold passages are anchored by verbatim text, not by chunk ids, so they survive re-chunking.
  - A passage token counts as *covered* by a chunk when it lies inside an in-order run of at least 3 tokens shared with the chunk (difflib alignment). A plain bag-of-words overlap does not count.
  - A **relevant chunk** comes from the gold document and covers at least 60% of the passage (`--threshold`).
  - A passage is **found at rank k** when the covered tokens of the top-k chunks from its document *together* reach 60%. A passage that straddles two chunks is therefore found at the rank of the second piece.
- **Retrieval metrics** are computed per answerable question over passage-level ranks, using a raw top-10 (`top_k=10, dedupe=False, max_per_document=0`):
  - recall@1/5/10 and hit@5;
  - MRR@10;
  - nDCG@10 with binary gains, clipped to 1.

  Unanswerable questions are excluded.
- **Strict vs any-document matching.** RBI issues near-identical Directions per entity type (commercial banks, NBFCs, RRBs, payments banks, …), so the same paragraph often exists verbatim in several documents.
  - **Strict** (`retrieval`, the **headline**) requires the chunk to come from the gold document. Questions name the entity, so the gold document is the right answer and a twin's copy is the wrong entity's rule.
  - **Any doc** (`retrieval_any_doc`, the same metric names) also accepts a chunk from *any* document that covers ≥ 60% of the gold passage at the same threshold.
  - The gap between the two is "right text, wrong entity's document". `wrong_document` makes it concrete: of the gold passages missed at k=5 under strict matching, how many had their text retrieved at ≤ 5 from another document (`found_in_other_document` / `passages_missed`, `share`).
  - Any-doc numbers can only be equal or higher. They are diagnostic, not the score.
- **CIs.** Percentile bootstrap over questions: 2000 resamples, seed 0, 95%.
- **Comparisons.** `comparisons[]` holds a *paired* bootstrap of mean(b − a) for every pair of configs and every metric, with the CI, a two-sided p-value and `significant` (true when the CI excludes 0). This is the evidence for "hybrid beats dense". It is not just two overlapping CIs.
- **Latency** p50/p95 is the retrieval pipeline's `timings_ms.total`, measured one request at a time.
- **Answer metrics.** These are computed only for `--answer-configs`, default `dense,hybrid_rerank`.
  - **faithfulness:** Ragas `ragas.metrics.collections.Faithfulness` (ragas 0.4) over the context the model saw. Citation markers are stripped first.
  - **answer_correctness:** an LLM judge using the rubric in `backend/niyam/evals/rubrics/answer_correctness.md`. The judge lists key points, each marked present, missing or contradicted. The score comes from those statuses: correct 1, partially correct 0.5, incorrect 0. The judge's own verdict label is kept but not used for the score. An abstention on an answerable question scores 0.
  - **citation_precision** (micro): the share of shown citations whose quote verifies in the cited chunk *and* whose chunk holds at least 25% of some gold passage (`--partial`). Citations on unanswerable questions are never relevant.
  - **abstention:** precision and recall, with "unanswerable" as the positive class, plus the false-abstention rate on answerable questions.
  - **failed answers** (`abstain_reason="model_output_invalid"`: the model replied with unparseable JSON or refused). These are reported separately in `answers.failed: {n, rate, ids}`.
    - They are **not abstentions**: the system made no judgement that the corpus lacks the answer, so they are excluded from abstention precision and recall.
    - They are **not outages**: the provider did answer, so the run continues.
    - They are excluded from citation precision and faithfulness, because there is no answer to check.
    - They **score 0 for correctness** on answerable questions, so failures can never raise correctness.
    - They are excluded from threshold calibration.
  - **Judge coverage.** Every answers block has `n_generated` and, when judged, `judge_coverage: {faithfulness|answer_correctness: {n_judged, n_eligible, complete}}` plus `judge_complete`.
    - Eligible means: non-abstained answers for faithfulness; answerable questions (plus failed answers) for correctness.
    - The Markdown shows `value (judged/eligible)` in every judged cell. It adds **PARTIAL** and a "PARTIAL: k of n judged" line whenever coverage is incomplete, for example after a quota stop.
  - **Diagnosis fields.** Every per-question answer carries `gold_in_context` and `gold_in_context_any_doc`: per gold passage, its rank in the generation context, or null. Refusals also keep the model's `raw_answer` from before citation verification.
  - **`llm_unavailable` is an outage.** It stops the answers phase and marks the run `partial`. It is never counted as an abstention.

## Abstention threshold (`calibration.json`)

- **Generation runs with the score gate off.** Answers are generated with `abstain_threshold=-inf`, and the harness applies the gate afterwards. That is equivalent to what the server does: below the threshold it abstains and does not call the LLM.
- **What is swept.** The sweep covers every midpoint between observed `hybrid_rerank` top cross-encoder logits.
- **Abstention rule.** The system abstains when the LLM path abstained OR score < t.
- **Rule for choosing t:** the largest t whose false-abstention rate on answerable questions is ≤ 10% (`--max-far`).
- **Saved outputs:**
  - the full curve, the in-sample point and a 5-fold out-of-fold estimate go into the run (`calibration`);
  - `calibrate` writes `evals/runs/calibration.json` = `{abstain_threshold, reranker_model, run_id, golden_version, rule, in_sample, cross_validated, ...}`. `niyam.generation.abstain.resolve_threshold()` reads this file. Setting `ABSTAIN_THRESHOLD` in `.env` overrides it.
- **Unsatisfiable rule.** The gate can only *add* abstentions. If the model alone already refuses more than `--max-far` of answerable questions, no threshold can satisfy the rule. The run then reports `rule_satisfiable: false` and a plain `note` ("rule unsatisfiable: LLM-level false abstention is X …"). `abstain_threshold` is `null`, the gate is not applied, and `calibration.json` is not written, so the API stays on its fallback.
- **Gate vs model.** `llm_level` holds the model's own abstention numbers (gate off). Each curve point adds `gate_catches_unanswerable` (unanswerable questions the model answered but the gate blocks), `gate_blocks_answerable` and `gate_block_rate_of_answered`.
- **Alternative rule (reported only).** `alternative.threshold` is the largest t at which the gate blocks ≤ `max-far` of the answerable questions the model answered. It is reported only; it is never applied or written.
- **Refusals.** `calibration.json` is only written from a `complete`, non-fake run (`run --write-calibration` and `calibrate` both refuse otherwise and exit 2). `--headline` on a partial run prints one line and exits 2.
- **Optimism.** The threshold is fitted on the set it is evaluated on, so quote the out-of-fold numbers.

## Headline run (what `/api/evals/latest` serves)

- `evals/runs/latest.json` = `{"run_id", "file", "marked_at"}`. It is written by `mark RUN_ID` or `run --headline`.
- Fake runs and partial runs are refused.
- The API should not parse the files itself. It should import:

```python
from niyam.evals.store import list_runs, load_run, latest_run   # stdlib only, cheap
GET /api/evals/runs       -> list_runs()          # [{id, created_at, label, n_questions, configs, fake, headline}]
GET /api/evals/runs/{id}  -> load_run(id)         # None -> 404 (ids are validated; no path traversal)
GET /api/evals/latest     -> latest_run()         # None -> 404 until a run is marked
```

## Run JSON (SPEC §7, plus additive fields)

```
{schema_version, id, created_at, label, fake, status: complete|partial, status_reason, git_sha,
 corpus:{documents, chunks}, models:{embedding, reranker, llm, judge},
 golden:{version, n, n_answerable, by_type},
 settings:{top_k, match_threshold, bootstrap, answer_configs, judge_configs, variants:{<name>:{rerank_top_n,...}},
           retrieval:{rerank_top_n, arm_top_k, rrf_k, context_top_k, max_chunks_per_document, context_twin_cap, lexical_backend, reranker_model, embedding_model}, ...},
 mode: retrieval_only|answers, answers_skipped_reason, judge_skipped_reason,
 configs:{<name>:{retrieval:{recall_at_1|recall_at_5|recall_at_10|hit_at_5|mrr_at_10|ndcg_at_10: {value, ci_low, ci_high, n}},
                  retrieval_any_doc:{same keys as retrieval},
                  wrong_document:{k, passages_missed, found_in_other_document, share},
                  latency_ms:{p50, p95, n},
                  answers?:{n, faithfulness, answer_correctness, citation_precision: {value, ci_low, ci_high, n},
                            abstention:{precision, recall, f1, false_abstention_rate, tp, fp, fn, tn, precision_ci, recall_ci, n_gated},
                            abstention_rate_answerable, judged}}},
 comparisons:[{metric, a, b, diff, ci_low, ci_high, p_value, n, significant}],
 calibration:{abstain_threshold, rule, in_sample, cross_validated, curve:[{threshold, precision, recall, false_abstention_rate, ...}]},
 judge_usage:{calls, cache_hits, retries, input_tokens, output_tokens},
 per_question:[{id, type, question, per_config:{<name>:{ranks_of_gold, recall_at_5, rr, ranks_of_gold_any_doc, recall_at_5_any_doc, rr_any_doc,
               metrics, top_score, latency_ms, retrieved:[{chunk_id, document_id, rank, score, relevant, relevant_any_doc}],
               abstained?, faithfulness?, answer?:{abstained, llm_abstained, abstain_reason, answer_markdown,
               citations:[{marker, chunk_id, verified, relevant}], context_chunk_ids, top_score, model, correctness?}}}}]}
```

A metric with no data has `value: null`. `settings.retrieval.context_twin_cap` records `CONTEXT_TWIN_CAP` (0 = disabled; `null` if the setting does not exist yet). It affects the answer context only, not the raw top-10 ranking that the retrieval metrics use. `rr` is RR@10.

## LLM budget (free tier)

- **Path of every judge call.** Rate limiter (`LLM_RPM`), then retry with exponential backoff and jitter on 429-per-minute, 5xx and timeouts, then an on-disk cache at `data/cache/judge/<model>/<sha256>.json`. The cache key is sha256 of (model, system, prompt, schema, temperature), so a rerun costs nothing.
- **Generation.** It goes through the shared `niyam.generation.llm` client with `cache=True`, which keeps its own cache under `data/cache/llm/`. When that module exists, the judge rides on the same client, so both share one process-wide rate limiter.
- **Daily cap reached.** A 429 that names a per-day quota, or `--max-llm-calls N`, stops the phase. The run is saved with `status: "partial"` and the CLI exits with code 2. Running the same command the next day replays the cached calls for free and continues.
- **Judge model.** The default is `gemini-3.5-flash-lite`, overridable with `JUDGE_MODEL` or `--judge-model`.
  - It is the current stable Flash-Lite id on the Gemini models page.
  - `gemini-2.5-flash` is deprecated and auto-routes to it.
  - The Gemini rate-limits page does **not** publish free-tier RPM/RPD for the Flash/Flash-Lite models. It says to check AI Studio. Read the real numbers there and set `LLM_RPM` accordingly.

**Arithmetic.** Take N questions, of which U are unanswerable, and an abstention rate a on answerable questions:

- generation: N calls per answer config;
- faithfulness: 2 judge calls (statement extraction, then NLI) per non-abstained answer;
- correctness: 1 judge call per non-abstained answerable question (abstentions score 0 without a call).

For N = 100, U = 15, a ≈ 10% and the default two answer configs (`dense`, `hybrid_rerank`):

- generation: 2 × 100 = **200 calls**;
- judge, per config: about 2 × 80 (faithfulness) + 77 (correctness) ≈ 237, so about **475 calls** for both configs;
- total about **675 calls**. At `LLM_RPM=10` that takes at least about 68 minutes.

**Fitting under a daily cap D.**

- Judge only the headline config (`--judge-configs hybrid_rerank`): about 437 calls in total.
- Or use different models for generation and the judge, since the quotas are per model.
- Or set `--max-llm-calls` just under D and rerun on the next day; the cache makes the resume free.

Answers are processed question-major across configs, so a partial run still has *paired* data on the same questions.

## Golden set files

- `golden/golden_v1.jsonl`: the set (SPEC §7 schema; `unanswerable` ⇒ `gold: []`; `multi_passage` ⇒ at least 2 passages).
- `golden/review_v1.jsonl`: one `{"id", "verdict": "pass"|"fix"|"drop", "issues": [...], "reviewer"}` line per question, from the independent second pass. `lint` fails on any verdict that is not `pass`.
- `golden/packets/`: authoring packets from `sample`.
- `golden/AUTHORING.md`: the authoring rules and the verification checklist.
