"""Ablation runner: golden set x retrieval configs -> run JSON (SPEC §7) + Markdown table.

Phases (question-major inside each phase so a run cut short by a quota still has *paired* data):

1. retrieval  every config, every question, ``top_k=10`` raw ranking -> ranks of gold, metrics, latency
2. answers    (``--answers`` and an LLM available) generation with the score gate disabled
3. calibrate  if ``hybrid_rerank`` ran: sweep the gate threshold, pick the operating point, apply it post
              hoc to ``hybrid_rerank`` answers (exactly what the server does: below threshold -> abstain,
              LLM not called)
4. judge      faithfulness (Ragas) + correctness (rubric) for ``judge_configs`` only (budget)
5. aggregate  bootstrap CIs per metric, paired bootstrap between configs, write files
"""

from __future__ import annotations

import asyncio
import math
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from niyam.evals import calibrate as calib
from niyam.evals.adapters import EVAL_TOP_K, AnswerRun, Backend, RetrievalRun, parse_variant
from niyam.evals.answer_metrics import abstention_stats, check_citations
from niyam.evals.golden import GoldenQuestion, GoldenSet
from niyam.evals.llm import BudgetExceeded, JudgeClient, QuotaExhausted
from niyam.evals.matching import GoldRef, MatchParams, RetrievedRef, judge_ranking
from niyam.evals.metrics import (
    RETRIEVAL_METRICS,
    bootstrap_mean,
    bootstrap_ratio,
    paired_bootstrap,
    per_question_metrics,
    percentile,
)

RUN_SCHEMA_VERSION = 1
GATED_CONFIG = "hybrid_rerank"
# The model replied but not with parseable JSON (or refused). Not an abstention (the system made no judgement
# that the corpus lacks the answer) and not an outage (the provider answered): a *failed answer*. It is counted
# in ``answers.failed``, excluded from abstention P/R, citation precision and faithfulness, and scores 0 for
# correctness on answerable questions (so failures can never raise correctness).
FAILED_REASON = "model_output_invalid"


@dataclass
class RunOptions:
    configs: list[str]
    label: str = "ablation"
    answers: bool = False
    answer_configs: list[str] | None = None  # None = all configs
    judge_configs: list[str] | None = None  # None = same as answer_configs
    match: MatchParams = field(default_factory=MatchParams)
    n_boot: int = 2000
    seed: int = 0
    max_far: float = 0.10
    fake: bool = False
    notes: str = ""


@dataclass
class _QState:
    q: GoldenQuestion
    retrieval: dict[str, RetrievalRun] = field(default_factory=dict)
    ranks: dict[str, list[int | None]] = field(default_factory=dict)
    relevant: dict[str, list[bool]] = field(default_factory=dict)
    ranks_any: dict[str, list[int | None]] = field(default_factory=dict)  # any-document matching
    relevant_any: dict[str, list[bool]] = field(default_factory=dict)
    answers: dict[str, AnswerRun] = field(default_factory=dict)
    gated: dict[str, bool] = field(default_factory=dict)
    faith: dict[str, float | None] = field(default_factory=dict)
    correct: dict[str, dict] = field(default_factory=dict)
    failed: dict[str, AnswerRun] = field(
        default_factory=dict
    )  # model_output_invalid: neither answer nor abstention

    @property
    def gold(self) -> list[GoldRef]:
        return [GoldRef(g.document_id, g.passage) for g in self.q.gold]


def git_sha(cwd: Path | None = None) -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def _slug(s: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in s.lower()).strip("-")[:40] or "run"


async def run_ablation(
    golden: GoldenSet,
    backend: Backend,
    opts: RunOptions,
    *,
    corpus_counts: dict[str, int] | None,
    judge: JudgeClient | None,
    llm_unavailable_reason: str | None = None,
    retrieval_settings: dict[str, Any] | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    run_id = f"{now.strftime('%Y%m%dT%H%M%SZ')}_{_slug(opts.label)}"
    states = [_QState(q) for q in golden.questions]
    status, status_reason = "complete", None

    # 1. retrieval
    for cfg in opts.configs:
        log(f"[retrieval] {cfg}: {len(states)} questions")
        for st in states:
            r = await backend.retrieve(st.q.question, cfg, EVAL_TOP_K)
            st.retrieval[cfg] = r
            refs = [RetrievedRef(h.chunk_id, h.document_id, h.text) for h in r.hits]
            j = judge_ranking(st.gold, refs, opts.match)
            st.ranks[cfg] = j.found_ranks
            st.relevant[cfg] = j.chunk_relevant
            jany = judge_ranking(st.gold, refs, opts.match, any_doc=True)
            st.ranks_any[cfg] = jany.found_ranks
            st.relevant_any[cfg] = jany.chunk_relevant

    # 2. answers
    answer_cfgs = (
        [c for c in (opts.answer_configs or opts.configs) if c in opts.configs and "@" not in c]
        if opts.answers
        else []  # variants (name@key=val) are retrieval-only
    )
    answers_skipped = None
    if opts.answers and llm_unavailable_reason:
        answers_skipped, answer_cfgs = llm_unavailable_reason, []
        log(f"[answers] skipped: {llm_unavailable_reason} -> retrieval-only run")
    if answer_cfgs:
        log(f"[answers] {', '.join(answer_cfgs)}: {len(states)} questions each")
        try:
            for i, st in enumerate(states, 1):
                for cfg in answer_cfgs:
                    a = await backend.answer(st.q.question, cfg)
                    if a.abstain_reason == "llm_unavailable":
                        # the server degrades gracefully; for evaluation that is an outage, not an abstention
                        raise QuotaExhausted(f"LLM unavailable while answering {st.q.id} ({cfg})")
                    if a.abstain_reason == FAILED_REASON:
                        st.failed[cfg] = (
                            a  # reported separately; excluded from abstention/citation/faithfulness
                        )
                        continue
                    st.answers[cfg] = a
                if i % 10 == 0:
                    log(f"  answered {i}/{len(states)}")
        except Exception as e:  # quota / provider outage: keep what we have, mark the run partial
            status, status_reason = "partial", f"answers stopped: {type(e).__name__}: {str(e)[:200]}"
            log(f"[answers] {status_reason}")

    # 3. calibration (gate on the rerank logit)
    calibration = None
    if GATED_CONFIG in opts.configs:
        use_llm = GATED_CONFIG in answer_cfgs
        items = []
        for st in states:
            if use_llm and GATED_CONFIG not in st.answers:
                continue
            ga = st.answers.get(GATED_CONFIG)
            score = (
                ga.top_score
                if ga is not None and ga.top_score is not None
                else st.retrieval[GATED_CONFIG].top_rerank_score
            )
            items.append(calib.CalibItem(score, not st.q.answerable, bool(ga and ga.abstained)))
        if items and any(it.score is not None for it in items):
            calibration = calib.calibrate(items, max_far=opts.max_far, seed=opts.seed)
            calibration["config"] = GATED_CONFIG
            t = calibration["abstain_threshold"]
            log(f"[calibrate] threshold={t} ({calibration['rule']})")
            for st in states:
                ga = st.answers.get(GATED_CONFIG)
                if (
                    ga is not None
                    and t is not None
                    and (ga.top_score is None or ga.top_score < t)
                    and not ga.abstained
                ):
                    st.gated[GATED_CONFIG] = True

    # 4. judge
    judge_cfgs = [c for c in (opts.judge_configs or answer_cfgs) if c in answer_cfgs]
    judge_skipped = None
    if answer_cfgs and judge is None:
        judge_skipped = "no judge available"
    if judge is not None and judge_cfgs:  # also after a partial answers phase: judge what exists
        from niyam.evals.judges import Correctness, Faithfulness, ragas_available

        faith = Faithfulness(judge) if ragas_available() else None
        if faith is None:
            judge_skipped = "ragas not installed (uv sync --extra evals): faithfulness skipped"
        corr = Correctness(judge)
        log(f"[judge] {judge.model} on {', '.join(judge_cfgs)}")
        try:
            for i, st in enumerate(states, 1):
                for cfg in judge_cfgs:
                    ja = st.answers.get(cfg)
                    if ja is None:
                        continue
                    a = ja
                    abst = a.abstained or st.gated.get(cfg, False)
                    if not abst and faith is not None:
                        st.faith[cfg] = await faith.score(
                            st.q.question, a.answer_markdown, [h.text for h in a.context]
                        )
                    if st.q.answerable:
                        st.correct[cfg] = await corr.score(
                            st.q.question, st.q.reference_answer, a.answer_markdown, abst
                        )
                if i % 10 == 0:
                    log(f"  judged {i}/{len(states)}  ({judge.stats.as_dict()})")
        except (QuotaExhausted, BudgetExceeded) as e:
            status, status_reason = (
                "partial",
                f"judge stopped: {type(e).__name__}: {str(e)[:200]} (rerun resumes from cache)",
            )
            log(f"[judge] {status_reason}")

    run = _assemble(
        run_id, now, golden, backend, opts, states, corpus_counts, answer_cfgs, judge_cfgs, calibration, judge
    )
    run["status"], run["status_reason"] = status, status_reason
    run["settings"]["retrieval"] = (
        retrieval_settings if retrieval_settings is not None else backend.retrieval_settings()
    )
    run["answers_skipped_reason"] = answers_skipped
    run["judge_skipped_reason"] = judge_skipped
    return run


# ---------------------------------------------------------------- aggregation


def _est(values: list[float], opts: RunOptions) -> dict:
    return bootstrap_mean(values, opts.n_boot, opts.seed).as_dict()


def _assemble(
    run_id, now, golden, backend, opts, states, corpus_counts, answer_cfgs, judge_cfgs, calibration, judge
):
    answerable = [st for st in states if st.q.answerable]
    configs: dict[str, Any] = {}
    per_q_metrics: dict[str, list[dict[str, float]]] = {}
    for cfg in opts.configs:
        pq = [per_question_metrics(st.ranks[cfg]) for st in answerable]
        pq_any = [per_question_metrics(st.ranks_any[cfg]) for st in answerable]
        per_q_metrics[cfg] = pq
        lat = [st.retrieval[cfg].timings_ms.get("total", math.nan) for st in states]
        entry: dict[str, Any] = {
            "retrieval": {m: _est([x[m] for x in pq], opts) for m in RETRIEVAL_METRICS},
            "retrieval_any_doc": {m: _est([x[m] for x in pq_any], opts) for m in RETRIEVAL_METRICS},
            "wrong_document": _wrong_document(answerable, cfg),
            "latency_ms": {"p50": percentile(lat, 50), "p95": percentile(lat, 95), "n": len(lat)},
        }
        if cfg in answer_cfgs:
            entry["answers"] = _answer_block(cfg, states, opts, judged=cfg in judge_cfgs)
        configs[cfg] = entry

    comparisons = []
    names = opts.configs
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            for m in RETRIEVAL_METRICS:
                d = paired_bootstrap(
                    [x[m] for x in per_q_metrics[a]],
                    [x[m] for x in per_q_metrics[b]],
                    metric=m,
                    a_name=a,
                    b_name=b,
                    n_boot=opts.n_boot,
                    seed=opts.seed,
                )
                comparisons.append(d.as_dict())

    models = dict(backend.models())
    models["judge"] = judge.model if judge is not None else None
    return {
        "schema_version": RUN_SCHEMA_VERSION,
        "id": run_id,
        "created_at": now.isoformat(timespec="seconds"),
        "label": opts.label,
        "fake": opts.fake,
        "git_sha": git_sha(),
        "corpus": corpus_counts or {"documents": None, "chunks": None},
        "models": models,
        "golden": {
            "version": golden.version,
            "n": golden.n,
            "by_type": golden.by_type(),
            "n_answerable": len(answerable),
        },
        "settings": {
            "backend": backend.name,
            "top_k": EVAL_TOP_K,
            "match_threshold": opts.match.threshold,
            "match_min_run": opts.match.min_run,
            "citation_partial_coverage": opts.match.partial,
            "bootstrap": {"n": opts.n_boot, "seed": opts.seed, "ci": 0.95, "method": "percentile"},
            "answer_configs": answer_cfgs,
            "judge_configs": judge_cfgs,
            "max_false_abstention_rate": opts.max_far,
            "retrieval": {},
            "variants": {c: dict(parse_variant(c)[1]) for c in opts.configs if "@" in c},
        },
        "mode": "answers" if answer_cfgs else "retrieval_only",
        "notes": opts.notes,
        "configs": configs,
        "comparisons": comparisons,
        "calibration": calibration,
        "judge_usage": judge.stats.as_dict() if judge is not None else None,
        "per_question": [_per_question(st, opts, answer_cfgs) for st in states],
    }


def _answer_block(cfg: str, states: list[_QState], opts: RunOptions, *, judged: bool) -> dict:
    have = [st for st in states if cfg in st.answers]
    abst = [st.answers[cfg].abstained or st.gated.get(cfg, False) for st in have]
    unans = [not st.q.answerable for st in have]
    ab = abstention_stats(abst, unans)
    # citation precision (micro over all shown citations; abstained answers show none)
    num, den = [], []
    for st, a_flag in zip(have, abst, strict=True):
        a = st.answers[cfg]
        if a_flag:
            num.append(0.0)
            den.append(0.0)
            continue
        checks = _citations(st, a, opts)
        num.append(float(sum(c.good for c in checks)))
        den.append(float(len(checks)))
    un_idx = [i for i, u in enumerate(unans) if u]
    abst_idx = [i for i, a in enumerate(abst) if a]
    block: dict[str, Any] = {
        "n": len(have),
        "abstention": {
            **ab.as_dict(),
            "precision_ci": bootstrap_ratio(
                [1.0 if unans[i] and abst[i] else 0.0 for i in range(len(have))],
                [1.0 if abst[i] else 0.0 for i in range(len(have))],
                opts.n_boot,
                opts.seed,
            ).as_dict(),
            "recall_ci": _est([1.0 if abst[i] else 0.0 for i in un_idx], opts),
            "n_abstained": len(abst_idx),
            "n_gated": sum(1 for st in have if st.gated.get(cfg)),
        },
        "citation_precision": bootstrap_ratio(num, den, opts.n_boot, opts.seed).as_dict(),
        "abstention_rate_answerable": _est(
            [1.0 if a else 0.0 for a, u in zip(abst, unans, strict=True) if not u], opts
        ),
        "judged": judged,
    }
    failed = [st for st in states if cfg in st.failed]
    block["failed"] = {
        "n": len(failed),
        "rate": round(len(failed) / (len(have) + len(failed)), 6) if have or failed else None,
        "ids": [st.q.id for st in failed],
    }
    block["n_generated"] = len(have) + len(failed)
    if judged:
        faith_vals: list[float] = [v for st in have if (v := st.faith.get(cfg)) is not None]
        block["faithfulness"] = _est(faith_vals, opts)
        corr_vals = [float(st.correct[cfg]["score"]) for st in have if st.q.answerable and cfg in st.correct]
        corr_vals += [0.0 for st in failed if st.q.answerable]
        block["answer_correctness"] = _est(corr_vals, opts)
        # how much of each judged metric actually got judged (a quota can stop the judge mid-run)
        f_elig = [st for st, ab in zip(have, abst, strict=True) if not ab]
        c_elig = [st for st in have if st.q.answerable]
        cov = {
            "faithfulness": {
                "n_judged": sum(1 for st in f_elig if cfg in st.faith),
                "n_eligible": len(f_elig),
            },
            "answer_correctness": {
                "n_judged": sum(1 for st in c_elig if cfg in st.correct)
                + sum(1 for st in failed if st.q.answerable),
                "n_eligible": len(c_elig) + sum(1 for st in failed if st.q.answerable),
            },
        }
        cov_out: dict[str, dict[str, Any]] = {
            m: {**v, "complete": v["n_judged"] == v["n_eligible"]} for m, v in cov.items()
        }
        block["judge_coverage"] = cov_out
        block["judge_complete"] = all(v["complete"] for v in cov_out.values())
    return block


def _gold_in_context(st: _QState, a: AnswerRun, opts: RunOptions, *, any_doc: bool) -> list[int | None]:
    """Per gold passage, its 1-based rank in the generation context (None = not in context)."""
    if not st.gold:
        return []
    refs = [RetrievedRef(h.chunk_id, h.document_id, h.text) for h in a.context]
    return judge_ranking(st.gold, refs, opts.match, any_doc=any_doc).found_ranks


def _wrong_document(answerable: list[_QState], cfg: str, k: int = 5) -> dict[str, Any]:
    """Of the gold passages missed at k under strict (same-document) matching, how many had their text
    retrieved at <= k from another document (an entity twin): "right text, wrong entity's document"."""
    missed = twin = 0
    for st in answerable:
        for r, ra in zip(st.ranks[cfg], st.ranks_any[cfg], strict=True):
            if r is None or r > k:
                missed += 1
                if ra is not None and ra <= k:
                    twin += 1
    return {
        "k": k,
        "passages_missed": missed,
        "found_in_other_document": twin,
        "share": round(twin / missed, 6) if missed else None,
    }


def _citations(st: _QState, a: AnswerRun, opts: RunOptions):
    lookup = {h.chunk_id: (h.document_id, h.text) for h in a.context}
    return check_citations(a.citations, lookup, st.gold, opts.match)


def _per_question(st: _QState, opts: RunOptions, answer_cfgs: list[str]) -> dict:
    per: dict[str, Any] = {}
    for cfg, r in st.retrieval.items():
        m = per_question_metrics(st.ranks[cfg]) if st.q.answerable else {}
        ma = per_question_metrics(st.ranks_any[cfg]) if st.q.answerable else {}
        e: dict[str, Any] = {
            "ranks_of_gold": st.ranks[cfg],
            "ranks_of_gold_any_doc": st.ranks_any[cfg],
            "recall_at_5_any_doc": _f(ma.get("recall_at_5")),
            "rr_any_doc": _f(ma.get("mrr_at_10")),
            "recall_at_5": _f(m.get("recall_at_5")),
            "rr": _f(m.get("mrr_at_10")),
            "metrics": {k: _f(v) for k, v in m.items()},
            "top_score": r.top_score,
            "latency_ms": r.timings_ms.get("total"),
            "retrieved": [
                {
                    "chunk_id": h.chunk_id,
                    "document_id": h.document_id,
                    "rank": h.rank or i,
                    "score": h.score,
                    "relevant": rel,
                    "relevant_any_doc": rel_any,
                }
                for i, (h, rel, rel_any) in enumerate(
                    zip(r.hits, st.relevant[cfg], st.relevant_any[cfg], strict=True), 1
                )
            ],
        }
        fa = st.failed.get(cfg)
        if fa is not None:
            e["answer"] = {
                "failed": True,
                "abstained": False,
                "abstain_reason": fa.abstain_reason,
                "answer_markdown": fa.answer_markdown,
                "citations": [],
                "context_chunk_ids": [h.chunk_id for h in fa.context],
                "top_score": fa.top_score,
                "model": fa.model,
            }
        a = st.answers.get(cfg)
        if a is not None:
            gated = st.gated.get(cfg, False)
            checks = _citations(st, a, opts) if not (a.abstained or gated) else []
            e["abstained"] = a.abstained or gated
            e["answer"] = {
                "abstained": a.abstained or gated,
                "llm_abstained": a.abstained,
                "abstain_reason": "low_retrieval_confidence" if gated else a.abstain_reason,
                "answer_markdown": a.answer_markdown,
                "citations": [
                    {
                        "marker": c.marker,
                        "chunk_id": c.chunk_id,
                        "verified": c.verified,
                        "relevant": c.relevant,
                    }
                    for c in checks
                ],
                "context_chunk_ids": [h.chunk_id for h in a.context],
                # diagnosis of (false) abstentions: was the gold text in what the model saw, and where
                "gold_in_context": _gold_in_context(st, a, opts, any_doc=False),
                # kept only for refusals, to tell a verifier drop from a model "not answerable"
                "raw_answer": a.raw_answer if a.abstained else None,
                "gold_in_context_any_doc": _gold_in_context(st, a, opts, any_doc=True),
                "top_score": a.top_score,
                "model": a.model,
            }
            if cfg in st.faith:
                e["faithfulness"] = st.faith[cfg]
            if cfg in st.correct:
                e["answer"]["correctness"] = st.correct[cfg]
        per[cfg] = e
    return {"id": st.q.id, "type": st.q.type, "question": st.q.question, "per_config": per}


def _f(x: float | None) -> float | None:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 6)


def run_sync(*args, **kwargs) -> dict[str, Any]:
    return asyncio.run(run_ablation(*args, **kwargs))
