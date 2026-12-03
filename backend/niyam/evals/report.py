"""Markdown before/after tables from a run JSON (for the README and the run's .md sidecar)."""

from __future__ import annotations

from typing import Any

RET_COLS = [
    ("recall_at_1", "R@1"),
    ("recall_at_5", "R@5"),
    ("recall_at_10", "R@10"),
    ("hit_at_5", "Hit@5"),
    ("mrr_at_10", "MRR@10"),
    ("ndcg_at_10", "nDCG@10"),
]


def _fmt(e: dict | None, ci: bool = True) -> str:
    if not e or e.get("value") is None:
        return "–"
    s = f"{e['value']:.3f}"
    if ci and e.get("ci_low") is not None:
        s += f" [{e['ci_low']:.2f}, {e['ci_high']:.2f}]"
    return s


def _num(x: float | None, nd: int = 3) -> str:
    return "–" if x is None else f"{x:.{nd}f}"


def retrieval_table(run: dict[str, Any], ci: bool = True) -> str:
    head = "| config | " + " | ".join(c for _, c in RET_COLS) + " | p50 ms | p95 ms |"
    sep = "|" + "---|" * (len(RET_COLS) + 3)
    rows = [head, sep]
    for name, c in run["configs"].items():
        r, lat = c["retrieval"], c.get("latency_ms", {})
        rows.append(
            f"| `{name}` | "
            + " | ".join(_fmt(r.get(k), ci) for k, _ in RET_COLS)
            + f" | {_num(lat.get('p50'), 0)} | {_num(lat.get('p95'), 0)} |"
        )
    return "\n".join(rows)


ANY_COLS = [
    ("recall_at_5", "R@5"),
    ("recall_at_10", "R@10"),
    ("mrr_at_10", "MRR@10"),
    ("ndcg_at_10", "nDCG@10"),
]


def any_doc_table(run: dict[str, Any]) -> str:
    """Strict (gold document) vs any-document matching, and how many strict misses were twin hits."""
    if not all("retrieval_any_doc" in c for c in run["configs"].values()):
        return ""
    head = (
        "| config | "
        + " | ".join(f"{lbl} strict / any doc" for _, lbl in ANY_COLS)
        + " | misses@5 found in another doc |"
    )
    rows = [head, "|" + "---|" * (len(ANY_COLS) + 2)]
    for name, c in run["configs"].items():
        s, a, w = c["retrieval"], c["retrieval_any_doc"], c.get("wrong_document") or {}
        cells = [f"{_fmt(s.get(k), False)} / {_fmt(a.get(k), False)}" for k, _ in ANY_COLS]
        share = w.get("share")
        wd = f"{w.get('found_in_other_document', 0)}/{w.get('passages_missed', 0)}"
        wd += f" ({share:.0%})" if share is not None else ""
        rows.append(f"| `{name}` | " + " | ".join(cells) + f" | {wd} |")
    return "\n".join(rows)


def delta_table(
    run: dict[str, Any],
    baseline: str | None = None,
    metrics: tuple[str, ...] = ("recall_at_5", "mrr_at_10", "ndcg_at_10"),
) -> str:
    names = list(run["configs"])
    if not names:
        return ""
    base = baseline or ("dense" if "dense" in names else names[0])
    cmp = {(d["a"], d["b"], d["metric"]): d for d in run.get("comparisons", [])}
    label = {k: v for k, v in RET_COLS}
    rows = [
        f"| vs `{base}` | " + " | ".join(f"Δ {label[m]} [95% CI]" for m in metrics) + " |",
        "|" + "---|" * (len(metrics) + 1),
    ]
    for name in names:
        if name == base:
            continue
        cells = []
        for m in metrics:
            d = cmp.get((base, name, m))
            sign = 1
            if d is None and (d := cmp.get((name, base, m))) is not None:
                sign = -1
            if d is None or d.get("diff") is None:
                cells.append("–")
                continue
            lo, hi = sorted((sign * d["ci_low"], sign * d["ci_high"]))
            star = " *" if d.get("significant") else ""
            cells.append(f"{sign * d['diff']:+.3f} [{lo:+.2f}, {hi:+.2f}]{star}")
        rows.append(f"| `{name}` | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def _judged(a: dict, cov: dict, metric: str) -> str:
    """Metric with its coverage; a metric judged on only part of the eligible answers is marked PARTIAL."""
    if not a.get("judged"):
        return "not judged"
    c = cov.get(metric)
    if not c:
        return _fmt(a.get(metric))
    tag = f" ({c['n_judged']}/{c['n_eligible']})"
    if not c.get("complete"):
        return (_fmt(a.get(metric)) if c["n_judged"] else "–") + tag + " PARTIAL"
    return _fmt(a.get(metric)) + tag


def judge_partial_note(run: dict[str, Any]) -> str:
    notes = []
    for name, c in run["configs"].items():
        a = c.get("answers") or {}
        for m, cv in (a.get("judge_coverage") or {}).items():
            if not cv.get("complete"):
                notes.append(f"`{name}` {m}: {cv['n_judged']} of {cv['n_eligible']} judged")
    return ("**PARTIAL: " + "; ".join(notes) + ".** Judged metrics cover only that subset.") if notes else ""


def answers_table(run: dict[str, Any]) -> str:
    rows = [
        "| config | generated | faithfulness (judged/eligible) | correctness (judged/eligible) | citation precision "
        "| abstention P | abstention R | false-abstain | failed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    any_rows = False
    for name, c in run["configs"].items():
        a = c.get("answers")
        if not a:
            continue
        any_rows = True
        ab = a["abstention"]
        cov = a.get("judge_coverage") or {}
        rows.append(
            f"| `{name}` | {a.get('n_generated', a.get('n', '?'))} | {_judged(a, cov, 'faithfulness')} | "
            f"{_judged(a, cov, 'answer_correctness')} | "
            f"{_fmt(a.get('citation_precision'))} | {_num(ab.get('precision'))} | {_num(ab.get('recall'))} | "
            f"{_num(ab.get('false_abstention_rate'))} | {(a.get('failed') or {}).get('n', 0)} |"
        )
    return "\n".join(rows) if any_rows else ""


def backfill(run: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a run written by an older harness so the report states coverage and calibration honestly:
    derive ``judge_coverage`` / ``n_generated`` from per_question, and recompute the calibration (with the
    unsatisfiable-rule check) from the stored scores. Returns a copy; the run file is not modified."""
    import copy

    from niyam.evals import calibrate as calib

    run = copy.deepcopy(run)
    pq = run.get("per_question") or []
    for name, c in run["configs"].items():
        a = c.get("answers")
        if not a or not a.get("judged") or "judge_coverage" in a:
            continue
        ents = [(q, q["per_config"].get(name) or {}) for q in pq]
        ents = [(q, e) for q, e in ents if e.get("answer")]
        f_elig = [e for _, e in ents if not e["answer"].get("abstained") and not e["answer"].get("failed")]
        c_elig = [e for q, e in ents if q["type"] != "unanswerable"]
        cov = {
            "faithfulness": {
                "n_judged": sum(1 for e in f_elig if "faithfulness" in e),
                "n_eligible": len(f_elig),
            },
            "answer_correctness": {
                "n_judged": sum(1 for e in c_elig if "correctness" in e["answer"]),
                "n_eligible": len(c_elig),
            },
        }
        a["judge_coverage"] = {m: {**v, "complete": v["n_judged"] == v["n_eligible"]} for m, v in cov.items()}
        a["judge_complete"] = all(v["complete"] for v in a["judge_coverage"].values())
        a.setdefault("n_generated", len(ents))
    cal = run.get("calibration")
    if cal and "rule_satisfiable" not in cal:
        items = []
        for q in pq:
            e = q["per_config"].get(cal.get("config") or "hybrid_rerank") or {}
            ans = e.get("answer")
            if not e:
                continue
            score = ans["top_score"] if ans and ans.get("top_score") is not None else e.get("top_score")
            items.append(
                calib.CalibItem(score, q["type"] == "unanswerable", bool(ans and ans.get("llm_abstained")))
            )
        if items:
            new = calib.calibrate(items, max_far=cal.get("max_false_abstention_rate", 0.10))
            new["config"] = cal.get("config")
            run["calibration"] = new
    return run


def render(run: dict[str, Any]) -> str:
    run = backfill(run)
    g, corpus = run["golden"], run.get("corpus") or {}
    parts = []
    if run.get("fake"):
        parts.append(
            "> **SAMPLE DATA** — produced by the fake backend for testing the harness. Not a measurement of Niyam.\n"
        )
    parts.append(
        f"Run `{run['id']}` · golden {g['version']} ({g['n']} questions, {g.get('n_answerable', '?')} answerable) · "
        f"corpus {corpus.get('documents', '?')} documents / {corpus.get('chunks', '?')} chunks · "
        f"status {run.get('status', '?')}\n"
    )
    parts.append("**Retrieval** (mean over answerable questions, 95% bootstrap CI):\n")
    parts.append(retrieval_table(run))
    adt = any_doc_table(run)
    if adt:
        parts.append(
            "\n**Strict vs any-document matching.** Strict (headline) requires the chunk to come from the gold "
            "document; *any doc* also accepts the same passage text from another document, e.g. the near-"
            "identical Direction issued for a different entity type. The gap is 'right text, wrong entity's "
            "document'.\n"
        )
        parts.append(adt)
    dt = delta_table(run)
    if dt:
        parts.append("\n**Differences** (paired bootstrap; * = CI excludes 0):\n")
        parts.append(dt)
    at = answers_table(run)
    if at:
        parts.append("\n**Answers**:\n")
        pn = judge_partial_note(run)
        if pn:
            parts.append(pn + "\n")
        parts.append(at)
    cal = run.get("calibration")
    if cal and cal.get("note"):
        ll = cal.get("llm_level") or {}
        alt = (cal.get("alternative") or {}).get("threshold")
        parts.append(
            f"\nAbstention threshold: **{cal['note']}** Model-level abstention: precision "
            f"{_num(ll.get('precision'))}, recall {_num(ll.get('recall'))}, false-abstention "
            f"{_num(ll.get('false_abstention_rate'))} ({ll.get('fp', '?')} answerable refused)."
            + (f" Gate-only alternative (not applied): {alt:.3f}." if alt is not None else "")
        )
    elif cal and cal.get("abstain_threshold") is not None:
        cv = cal.get("cross_validated") or {}
        parts.append(
            f"\nAbstention threshold (`{cal.get('config')}` rerank logit): **{cal['abstain_threshold']:.3f}** — "
            f"rule: {cal['rule']}. Out-of-fold abstention P/R: {_num(cv.get('precision'))} / {_num(cv.get('recall'))}."
        )
    base = [c for c in run["configs"] if "@" not in c]
    variants = [c for c in run["configs"] if "@" in c]
    parts.append(
        f"\nReproduce: `cd backend && uv run python -m niyam.evals run --configs {','.join(base)}"
        + "".join(f" --variant {v}" for v in variants)
        + f"{' --answers' if run.get('mode') == 'answers' else ''}`"
    )
    return "\n".join(parts) + "\n"
