"""Retrieval metrics over passage-level gold, plus seeded bootstrap CIs and paired bootstrap tests.

Per question (answerable questions only), with ``found_ranks`` = rank at which each gold passage is found
(see ``matching.judge_ranking``) and n = number of gold passages:

* recall@k  = |{p : rank(p) <= k}| / n
* hit@k     = 1 if any rank(p) <= k else 0
* RR@k      = 1 / min rank(p) if that is <= k else 0          (MRR@k is the mean)
* nDCG@k    = DCG / IDCG, DCG = sum over found p with rank <= k of 1/log2(rank+1),
              IDCG = sum_{i=1}^{min(n,k)} 1/log2(i+1); clipped to 1 (one chunk may complete two passages).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

Ranks = Sequence[int | None]


def recall_at(ranks: Ranks, k: int) -> float:
    if not ranks:
        return float("nan")
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)


def hit_at(ranks: Ranks, k: int) -> float:
    if not ranks:
        return float("nan")
    return 1.0 if any(r is not None and r <= k for r in ranks) else 0.0


def rr_at(ranks: Ranks, k: int) -> float:
    if not ranks:
        return float("nan")
    found = [r for r in ranks if r is not None and r <= k]
    return 1.0 / min(found) if found else 0.0


def ndcg_at(ranks: Ranks, k: int) -> float:
    if not ranks:
        return float("nan")
    dcg = sum(1.0 / math.log2(r + 1) for r in ranks if r is not None and r <= k)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(ranks), k) + 1))
    return min(1.0, dcg / idcg)


RETRIEVAL_METRICS: dict[str, Callable[[Ranks], float]] = {
    "recall_at_1": lambda r: recall_at(r, 1),
    "recall_at_5": lambda r: recall_at(r, 5),
    "recall_at_10": lambda r: recall_at(r, 10),
    "hit_at_5": lambda r: hit_at(r, 5),
    "mrr_at_10": lambda r: rr_at(r, 10),
    "ndcg_at_10": lambda r: ndcg_at(r, 10),
}


def per_question_metrics(ranks: Ranks) -> dict[str, float]:
    return {name: fn(ranks) for name, fn in RETRIEVAL_METRICS.items()}


# ---------------------------------------------------------------- bootstrap


@dataclass(slots=True)
class Estimate:
    value: float | None
    ci_low: float | None
    ci_high: float | None
    n: int

    def as_dict(self) -> dict[str, float | int | None]:
        return {"value": self.value, "ci_low": self.ci_low, "ci_high": self.ci_high, "n": self.n}


def _clean(x: float | None) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), 6)


def _resample_idx(n: int, n_boot: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, n, size=(n_boot, n))


def bootstrap_mean(
    values: Sequence[float], n_boot: int = 2000, seed: int = 0, alpha: float = 0.05
) -> Estimate:
    """Percentile bootstrap CI of the mean, resampling questions. NaNs are dropped first."""
    arr = np.asarray([v for v in values if v is not None and math.isfinite(v)], dtype=float)
    n = int(arr.size)
    if n == 0:
        return Estimate(None, None, None, 0)
    mean = float(arr.mean())
    if n == 1:
        return Estimate(_clean(mean), _clean(mean), _clean(mean), 1)
    boots = arr[_resample_idx(n, n_boot, seed)].mean(axis=1)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    return Estimate(_clean(mean), _clean(lo), _clean(hi), n)


def bootstrap_ratio(
    num: Sequence[float], den: Sequence[float], n_boot: int = 2000, seed: int = 0, alpha: float = 0.05
) -> Estimate:
    """CI for sum(num)/sum(den) (micro-average), resampling questions. Questions with den == 0 still count
    as resampling units; a resample whose denominator is 0 is skipped."""
    a = np.asarray(num, dtype=float)
    b = np.asarray(den, dtype=float)
    n = int(a.size)
    if n == 0 or b.sum() == 0:
        return Estimate(None, None, None, int((b > 0).sum()) if n else 0)
    value = float(a.sum() / b.sum())
    idx = _resample_idx(n, n_boot, seed)
    sa, sb = a[idx].sum(axis=1), b[idx].sum(axis=1)
    ok = sb > 0
    boots = sa[ok] / sb[ok]
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    return Estimate(_clean(value), _clean(lo), _clean(hi), int((b > 0).sum()))


@dataclass(slots=True)
class PairedDiff:
    metric: str
    a: str
    b: str
    diff: float | None  # mean(b - a)
    ci_low: float | None
    ci_high: float | None
    p_value: float | None  # two-sided, from the bootstrap distribution of the difference
    n: int

    @property
    def significant(self) -> bool:
        return self.ci_low is not None and self.ci_high is not None and (self.ci_low > 0 or self.ci_high < 0)

    def as_dict(self) -> dict[str, object]:
        return {
            "metric": self.metric,
            "a": self.a,
            "b": self.b,
            "diff": self.diff,
            "ci_low": self.ci_low,
            "ci_high": self.ci_high,
            "p_value": self.p_value,
            "n": self.n,
            "significant": self.significant,
        }


def paired_bootstrap(
    a_values: Sequence[float],
    b_values: Sequence[float],
    *,
    metric: str = "",
    a_name: str = "a",
    b_name: str = "b",
    n_boot: int = 2000,
    seed: int = 0,
    alpha: float = 0.05,
) -> PairedDiff:
    """Paired bootstrap of mean(b - a) over the same questions (pairs with a NaN on either side dropped).

    p-value: 2 * min(P*(d <= 0), P*(d >= 0)) over the bootstrap distribution, capped at 1 — the usual
    percentile-bootstrap test of "no difference". With n_boot=2000 its resolution is 1/1000."""
    pairs = [
        (x, y)
        for x, y in zip(a_values, b_values, strict=True)
        if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)
    ]
    n = len(pairs)
    if n == 0:
        return PairedDiff(metric, a_name, b_name, None, None, None, None, 0)
    d = np.asarray([y - x for x, y in pairs], dtype=float)
    mean = float(d.mean())
    if n == 1 or np.all(d == d[0]):
        p = 1.0 if mean == 0 else 0.0
        return PairedDiff(metric, a_name, b_name, _clean(mean), _clean(mean), _clean(mean), p, n)
    boots = d[_resample_idx(n, n_boot, seed)].mean(axis=1)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    p = min(1.0, 2 * min(float((boots <= 0).mean()), float((boots >= 0).mean())))
    return PairedDiff(metric, a_name, b_name, _clean(mean), _clean(lo), _clean(hi), round(p, 4), n)


def percentile(values: Sequence[float], q: float) -> float | None:
    arr = np.asarray([v for v in values if v is not None and math.isfinite(v)], dtype=float)
    return None if arr.size == 0 else round(float(np.percentile(arr, q)), 2)
