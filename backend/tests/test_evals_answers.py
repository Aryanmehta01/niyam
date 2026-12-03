import pytest

from niyam.evals.answer_metrics import abstention_stats, check_citations, quote_verifies
from niyam.evals.calibrate import CalibItem, calibrate, choose, curve
from niyam.evals.judges import KeyPoint, derived_verdict, strip_markers
from niyam.evals.matching import GoldRef, MatchParams

PASSAGE = "the bank may restrict the operations in the account until the records are updated"


def test_quote_verification():
    chunk = "Where silent, the Bank may restrict the\noperations in the account."
    assert quote_verifies("the bank may restrict the operations", chunk)
    assert not quote_verifies("the bank must close the account", chunk)
    assert not quote_verifies("", chunk)


def test_citation_precision_inputs():
    gold = [GoldRef("d1", PASSAGE)]
    lookup = {1: ("d1", "x " + PASSAGE), 2: ("d2", "other text entirely here"), 3: ("d1", PASSAGE)}
    cites = [
        {"marker": 1, "chunk_id": 1, "quote": "the bank may restrict"},  # verified + relevant
        {"marker": 2, "chunk_id": 2, "quote": "other text"},  # verified, irrelevant
        {"marker": 3, "chunk_id": 3, "quote": "invented quote not in chunk"},  # relevant, unverified
        {"marker": 4, "chunk_id": 99, "quote": "x"},  # not in context
    ]
    checks = check_citations(cites, lookup, gold, MatchParams())
    assert [c.good for c in checks] == [True, False, False, False]
    assert [c.verified for c in checks] == [True, True, False, False]


def test_abstention_precision_recall_hand_computed():
    abst = [True, True, False, True, False, False]
    unans = [True, False, True, True, False, False]
    s = abstention_stats(abst, unans)
    assert (s.tp, s.fp, s.fn, s.tn) == (2, 1, 1, 2)
    assert s.precision == pytest.approx(2 / 3) and s.recall == pytest.approx(2 / 3)
    assert s.false_abstention_rate == pytest.approx(1 / 3)


def test_abstention_undefined_cases():
    s = abstention_stats([False, False], [False, False])
    assert s.precision is None and s.recall is None


def _items():
    # answerable questions mostly score high, unanswerable low
    ans = [5.0, 4.0, 3.5, 3.0, 2.0, 1.0, 0.5, 6.0, 7.0, -1.0]
    un = [-3.0, -2.0, 0.0, 1.5]
    return [CalibItem(s, False) for s in ans] + [CalibItem(s, True) for s in un]


def test_calibration_rule_largest_threshold_within_far():
    items = _items()
    t = choose(items, max_far=0.10)  # 10 answerable -> at most 1 false abstention
    # thresholds above -1.0 (and below 0.5) abstain on exactly 1 answerable; next step (0.5..1.0) makes 2
    assert -1.0 < t < 0.5
    assert t == pytest.approx(0.25)  # midpoint of 0.0 and 0.5 is the largest candidate within the rule
    res = calibrate(items, max_far=0.10)
    assert res["in_sample"]["fp"] == 1 and res["in_sample"]["tp"] == 3  # -3, -2, 0 abstained; 1.5 answered
    assert res["abstain_threshold"] == pytest.approx(0.25)


def test_calibration_curve_monotone_and_llm_abstentions_count():
    items = _items()
    c = curve(items)
    fars = [p["false_abstention_rate"] for p in c]
    assert fars == sorted(fars)
    # LLM-path abstention on an unanswerable question is a true positive at every threshold
    items2 = [*items[:-1], CalibItem(1.5, True, llm_abstained=True)]
    assert calibrate(items2)["in_sample"]["tp"] == 4


def test_calibration_cv_present():
    assert calibrate(_items())["cross_validated"]["k"] == 5


def test_strip_markers_and_derived_verdict():
    assert strip_markers("It is 15% [1]. Also [2, 3] this.") == "It is 15%. Also this."
    P, M, C = "present", "missing", "contradicted"
    kp = lambda *s: [KeyPoint(point="p", status=x) for x in s]  # noqa: E731
    assert derived_verdict(kp(P, P)) == "correct"
    assert derived_verdict(kp(P, M)) == "partially_correct"
    assert derived_verdict(kp(P, C)) == "incorrect"
    assert derived_verdict(kp(M)) == "incorrect"
    assert derived_verdict([]) == "incorrect"


def test_calibration_unsatisfiable_when_model_refuses_too_much(tmp_path):
    from niyam.evals.calibrate import write_calibration

    # 10 answerable, the model itself refuses 2 (FAR 0.2 with the gate off) -> no threshold can meet 0.10
    items = [CalibItem(float(i), False, llm_abstained=i < 2) for i in range(10)] + [CalibItem(-5.0, True)]
    res = calibrate(items, max_far=0.10)
    assert res["abstain_threshold"] is None and res["rule_satisfiable"] is False
    assert "rule unsatisfiable" in res["note"] and "0.200" in res["note"]
    assert res["llm_level"]["fp"] == 2
    # the gate's own effect is reported separately from the model's
    p = res["curve"][1]  # threshold between -5 and 0: gate blocks only the unanswerable
    assert p["gate_catches_unanswerable"] == 1 and p["gate_blocks_answerable"] == 0
    with pytest.raises(ValueError, match="unsatisfiable"):
        write_calibration(tmp_path / "c.json", res, reranker_model="r", run_id="x", golden_version="v1")


def test_write_calibration_refuses_partial(tmp_path):
    from niyam.evals.calibrate import write_calibration

    res = calibrate(_items())
    with pytest.raises(ValueError, match="partial"):
        write_calibration(
            tmp_path / "c.json", res, reranker_model="r", run_id="x", golden_version="v1", status="partial"
        )
    write_calibration(tmp_path / "c.json", res, reranker_model="r", run_id="x", golden_version="v1")
    assert (tmp_path / "c.json").exists()
