import math

import pytest

from niyam.evals.metrics import (
    bootstrap_mean,
    bootstrap_ratio,
    hit_at,
    ndcg_at,
    paired_bootstrap,
    per_question_metrics,
    recall_at,
    rr_at,
)


def test_single_passage_rank_3():
    r = [3]
    assert recall_at(r, 1) == 0 and recall_at(r, 5) == 1
    assert hit_at(r, 5) == 1
    assert rr_at(r, 10) == pytest.approx(1 / 3)
    # DCG = 1/log2(4) = 0.5 ; IDCG = 1
    assert ndcg_at(r, 10) == pytest.approx(0.5)


def test_two_passages_one_missing():
    r = [2, None]
    assert recall_at(r, 5) == 0.5 and recall_at(r, 1) == 0
    assert hit_at(r, 5) == 1
    assert rr_at(r, 10) == 0.5
    # DCG = 1/log2(3) = 0.63093 ; IDCG = 1 + 1/log2(3) = 1.63093
    assert ndcg_at(r, 10) == pytest.approx((1 / math.log2(3)) / (1 + 1 / math.log2(3)))


def test_two_passages_found_at_1_and_4():
    r = [4, 1]
    # DCG = 1 + 1/log2(5) = 1.43068 ; IDCG = 1.63093 -> 0.87722
    assert ndcg_at(r, 10) == pytest.approx((1 + 1 / math.log2(5)) / (1 + 1 / math.log2(3)))
    assert rr_at(r, 10) == 1.0


def test_beyond_cutoff_counts_zero():
    r = [11]
    assert recall_at(r, 10) == 0 and rr_at(r, 10) == 0 and ndcg_at(r, 10) == 0 and hit_at(r, 5) == 0


def test_one_chunk_completing_two_passages_is_clipped():
    assert ndcg_at([1, 1], 10) == 1.0


def test_empty_gold_is_nan():
    assert math.isnan(recall_at([], 5)) and math.isnan(ndcg_at([], 10))


def test_per_question_metrics_keys():
    m = per_question_metrics([1])
    assert set(m) == {"recall_at_1", "recall_at_5", "recall_at_10", "hit_at_5", "mrr_at_10", "ndcg_at_10"}
    assert all(v == 1.0 for v in m.values())


def test_mrr_over_questions_hand_computed():
    qs = [[1], [2], [None], [4]]
    vals = [rr_at(r, 10) for r in qs]
    assert sum(vals) / 4 == pytest.approx((1 + 0.5 + 0 + 0.25) / 4)


def test_bootstrap_mean_seeded_and_brackets_mean():
    vals = [0, 1, 1, 0, 1, 1, 1, 0, 1, 1]
    a = bootstrap_mean(vals, n_boot=1000, seed=3)
    b = bootstrap_mean(vals, n_boot=1000, seed=3)
    assert a == b
    assert a.value == pytest.approx(0.7)
    assert a.ci_low <= 0.7 <= a.ci_high and a.ci_low >= 0 and a.ci_high <= 1
    assert a.n == 10


def test_bootstrap_constant_has_zero_width():
    e = bootstrap_mean([0.5] * 8, n_boot=200, seed=0)
    assert e.ci_low == e.ci_high == 0.5


def test_bootstrap_drops_nan_and_handles_empty():
    assert bootstrap_mean([float("nan"), 1.0, 1.0], seed=0).n == 2
    assert bootstrap_mean([], seed=0).value is None


def test_bootstrap_ratio_micro_average():
    e = bootstrap_ratio([2, 0, 1], [2, 1, 1], n_boot=500, seed=0)
    assert e.value == pytest.approx(3 / 4)
    assert e.n == 3
    assert bootstrap_ratio([0, 0], [0, 0]).value is None


def test_paired_bootstrap_detects_consistent_improvement():
    a = [0.0] * 30 + [1.0] * 10
    b = [1.0] * 30 + [1.0] * 10  # b better on 30 of 40, never worse
    d = paired_bootstrap(a, b, metric="hit_at_5", a_name="dense", b_name="hybrid", n_boot=2000, seed=1)
    assert d.diff == pytest.approx(0.75)
    assert d.significant and d.ci_low > 0 and d.p_value < 0.01


def test_paired_bootstrap_no_difference_is_not_significant():
    a = [1, 0, 1, 0, 1, 0, 1, 0]
    b = [0, 1, 0, 1, 1, 0, 1, 0]  # same mean, swapped wins
    d = paired_bootstrap(a, b, n_boot=2000, seed=1)
    assert d.diff == 0 and not d.significant and d.p_value > 0.5


def test_paired_bootstrap_identical_inputs():
    d = paired_bootstrap([0.2, 0.4], [0.2, 0.4])
    assert d.diff == 0 and d.p_value == 1.0 and not d.significant


def test_paired_bootstrap_is_paired_not_independent():
    # large between-question variance, tiny but consistent per-question gain: only a paired test sees it
    a = [i / 10 for i in range(20)]
    b = [x + 0.01 for x in a]
    d = paired_bootstrap(a, b, n_boot=1000, seed=0)
    assert d.significant and d.diff == pytest.approx(0.01)
