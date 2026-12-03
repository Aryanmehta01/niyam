"""Abstention-threshold calibration over the top cross-encoder score (``hybrid_rerank``).

The server abstains when ``answerable`` is false / no citation verifies (the *LLM* path) or when the top
rerank logit is below ``ABSTAIN_THRESHOLD`` (the *score gate*). For each question we know the score, whether
the LLM path abstained (answers run with the gate disabled), and whether the question is unanswerable.
For a candidate threshold t the system abstains iff ``llm_abstained or score is None or score < t``.

Operating-point rule (stated, deterministic):
    choose the LARGEST t whose false-abstention rate on answerable questions is <= ``max_far``
    (default 0.10, i.e. refuse at most 1 in 10 answerable questions); since raising t only adds
    abstentions, this is also the t with the highest unanswerable recall under that constraint.
    Candidate thresholds are midpoints between consecutive distinct scores, so the chosen value never
    sits exactly on an observed score.

If even the lowest threshold (gate effectively off) breaks the rule, because the LLM path alone already
refuses more than ``max_far`` of answerable questions, the rule is UNSATISFIABLE: no threshold is chosen,
nothing is written for the API, and the report says so. The gate can only add abstentions.

Every curve point separates the gate's effect from the model's: ``gate_catches_unanswerable`` (unanswerable
questions the model answered but the gate blocks), ``gate_blocks_answerable`` (answerable questions the
model answered but the gate blocks); the model's own abstentions are reported once in ``llm_level``.

Without answers (retrieval-only), ``llm_abstained`` is all False and the curve is the score gate alone.
Because the threshold is fitted on the golden set it is evaluated on, the in-sample abstention numbers are
optimistic; ``cross_validated`` reports the same rule applied out-of-fold (seeded k-fold).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from niyam.evals.answer_metrics import abstention_stats

RULE = "largest threshold with false-abstention rate on answerable questions <= {max_far:.2f}"


@dataclass(slots=True)
class CalibItem:
    score: float | None
    unanswerable: bool
    llm_abstained: bool = False


def _abstains(items: Sequence[CalibItem], t: float) -> list[bool]:
    return [it.llm_abstained or it.score is None or it.score < t for it in items]


def _gated(it: CalibItem, t: float) -> bool:
    return not it.llm_abstained and (it.score is None or it.score < t)


def candidates(items: Sequence[CalibItem]) -> list[float]:
    s = sorted({it.score for it in items if it.score is not None and math.isfinite(it.score)})
    if not s:
        return []
    mids = [(a + b) / 2 for a, b in zip(s, s[1:], strict=False)]
    return [s[0] - 1.0, *mids, s[-1] + 1.0]


def llm_level(items: Sequence[CalibItem]) -> dict[str, float | int | None]:
    """The model's own abstention behaviour (score gate off)."""
    st = abstention_stats([it.llm_abstained for it in items], [it.unanswerable for it in items])
    return st.as_dict()


def curve(items: Sequence[CalibItem]) -> list[dict[str, float | int | None]]:
    out = []
    un = [it.unanswerable for it in items]
    n_llm_answered_answerable = sum(1 for it in items if not it.unanswerable and not it.llm_abstained)
    for t in candidates(items):
        st = abstention_stats(_abstains(items, t), un)
        blocks = sum(1 for it in items if not it.unanswerable and _gated(it, t))
        out.append(
            {
                "threshold": round(t, 6),
                **st.as_dict(),
                "gate_catches_unanswerable": sum(1 for it in items if it.unanswerable and _gated(it, t)),
                "gate_blocks_answerable": blocks,
                "gate_block_rate_of_answered": round(blocks / n_llm_answered_answerable, 6)
                if n_llm_answered_answerable
                else None,
            }
        )
    return out


def choose(items: Sequence[CalibItem], max_far: float = 0.10) -> float | None:
    """Largest t with false-abstention <= max_far; None when no t satisfies the rule."""
    best: float | None = None
    un = [it.unanswerable for it in items]
    for t in candidates(items):
        far = abstention_stats(_abstains(items, t), un).false_abstention_rate
        if far is None or far <= max_far + 1e-12:
            best = t
    return best


def choose_gate_only(items: Sequence[CalibItem], max_block: float = 0.10) -> float | None:
    """Alternative rule (reported, never applied automatically): largest t at which the gate blocks at most
    ``max_block`` of the answerable questions the model did answer."""
    ok: list[float] = []
    for p in curve(items):
        rate, t = p["gate_block_rate_of_answered"], p["threshold"]
        if rate is not None and t is not None and float(rate) <= max_block + 1e-12:
            ok.append(float(t))
    return max(ok) if ok else None


def cross_validated(items: Sequence[CalibItem], max_far: float = 0.10, k: int = 5, seed: int = 0) -> dict:
    n = len(items)
    if n < k * 2:
        return {"k": k, "note": "too few questions for cross-validation"}
    rng = np.random.default_rng(seed)
    order = rng.permutation(n)
    folds = np.array_split(order, k)
    abst = [False] * n
    for f in folds:
        held = set(int(i) for i in f)
        train = [items[i] for i in range(n) if i not in held]
        t = choose(train, max_far)
        for i in held:
            it = items[i]
            abst[i] = it.llm_abstained or (t is not None and (it.score is None or it.score < t))
    st = abstention_stats(abst, [it.unanswerable for it in items])
    return {"k": k, "seed": seed, **st.as_dict()}


def calibrate(items: Sequence[CalibItem], *, max_far: float = 0.10, seed: int = 0) -> dict:
    t = choose(items, max_far)
    un = [it.unanswerable for it in items]
    llm = llm_level(items)
    satisfiable = t is not None
    note = None
    if not satisfiable:
        far = llm.get("false_abstention_rate")
        note = (
            f"rule unsatisfiable: LLM-level false abstention is {far:.3f} (> {max_far:.2f}) with the gate off; "
            "the score gate can only add abstentions, so no threshold meets the rule. No threshold chosen."
            if far is not None
            else "rule unsatisfiable: no answerable questions with scores"
        )
    alt = choose_gate_only(items, max_far)
    return {
        "abstain_threshold": None if t is None else round(t, 6),
        "rule": RULE.format(max_far=max_far),
        "rule_satisfiable": satisfiable,
        "note": note,
        "max_false_abstention_rate": max_far,
        "n": len(items),
        "n_unanswerable": sum(un),
        "uses_llm_abstentions": any(it.llm_abstained for it in items),
        "llm_level": llm,
        "in_sample": abstention_stats(_abstains(items, t), un).as_dict() if t is not None else None,
        "cross_validated": cross_validated(items, max_far, seed=seed),
        "alternative": {
            "rule": f"largest threshold at which the gate blocks <= {max_far:.2f} of the answerable questions "
            "the model answered (reported only; not applied or written)",
            "threshold": None if alt is None else round(alt, 6),
        },
        "curve": curve(items),
    }


def write_calibration(
    path: Path,
    result: dict,
    *,
    reranker_model: str | None,
    run_id: str | None,
    golden_version: str | None,
    fake: bool = False,
    status: str = "complete",
) -> None:
    """Write the file ``niyam.generation.abstain.resolve_threshold`` reads (evals/runs/calibration.json)."""
    if fake:
        raise ValueError("refusing to write calibration.json from a fake run")
    if status != "complete":
        raise ValueError(f"refusing to write calibration.json from a {status!r} run; finish it first")
    if result.get("abstain_threshold") is None:
        raise ValueError(result.get("note") or "no threshold could be chosen (no rerank scores)")
    doc = {
        "abstain_threshold": result["abstain_threshold"],
        "reranker_model": reranker_model,
        "run_id": run_id,
        "golden_version": golden_version,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "rule": result["rule"],
        "in_sample": result["in_sample"],
        "cross_validated": result["cross_validated"],
        "n": result["n"],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
