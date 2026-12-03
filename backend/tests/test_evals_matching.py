from niyam.evals.matching import (
    GoldRef,
    MatchParams,
    RetrievedRef,
    coverage,
    covered_positions,
    judge_ranking,
)
from niyam.evals.text import longest_common_run, normalize_ws, tokens

PASSAGE = "the bank may restrict the operations in the account until the records are updated"  # 14 tokens


def test_normalize_and_tokens():
    assert normalize_ws("  a b\n\t“c”  ") == 'a b "c"'
    assert tokens("Rs. 1,00,000 within 7.5 per cent") == ["rs", "1,00,000", "within", "7.5", "per", "cent"]


def test_full_coverage_and_case_whitespace_insensitive():
    chunk = "Intro text. The Bank may  restrict the operations\nin the account until the records are updated. More."
    assert coverage(PASSAGE, chunk) == 1.0


def test_bag_of_words_overlap_does_not_count():
    # every passage word appears, but never in runs of >= 3 in order
    chunk = "updated records the until account the in operations the restrict may bank the"
    assert coverage(PASSAGE, chunk) == 0.0


def test_partial_coverage_fraction():
    chunk = "Rules: the bank may restrict the operations in some cases."  # first 7 tokens of the passage
    assert len(tokens(PASSAGE)) == 14
    assert covered_positions(PASSAGE, chunk) == frozenset(range(7))
    assert abs(coverage(PASSAGE, chunk) - 7 / 14) < 1e-9


def test_short_run_threshold_respected():
    chunk = "the bank said nothing"  # 2-token run only
    assert coverage(PASSAGE, chunk, min_run=3) == 0.0


def _straddle():
    first = "Where the customer is silent the bank may restrict the operations in"  # 7 passage tokens
    second = "the account until the records are updated. Credits are exempt."  # 7 passage tokens
    return first, second


def test_straddling_passage_found_at_second_piece():
    first, second = _straddle()
    gold = [GoldRef("d1", PASSAGE)]
    ret = [RetrievedRef(1, "d1", first), RetrievedRef(9, "d2", "unrelated"), RetrievedRef(2, "d1", second)]
    j = judge_ranking(gold, ret, MatchParams(threshold=0.6))
    # neither piece alone reaches 60% (7/14 each) ...
    assert j.chunk_relevant == [False, False, False]
    # ... but both are legitimate to cite (>= 25%) and the union completes the passage at rank 3
    assert j.chunk_partial == [True, False, True]
    assert j.found_ranks == [3]


def test_straddle_majority_piece_is_relevant_alone():
    chunk = "the bank may restrict the operations in the account until the"  # 11/14 = .79
    j = judge_ranking([GoldRef("d1", PASSAGE)], [RetrievedRef(5, "d1", chunk)])
    assert j.chunk_relevant == [True]
    assert j.found_ranks == [1]


def test_wrong_document_never_relevant():
    j = judge_ranking([GoldRef("d1", PASSAGE)], [RetrievedRef(5, "d9", PASSAGE)])
    assert j.found_ranks == [None] and j.chunk_relevant == [False]


def test_threshold_configurable():
    chunk = "x " + " ".join(tokens(PASSAGE)[:9])  # 9/14 = .64
    assert judge_ranking(
        [GoldRef("d", PASSAGE)], [RetrievedRef(1, "d", chunk)], MatchParams(threshold=0.6)
    ).found_ranks == [1]
    assert judge_ranking(
        [GoldRef("d", PASSAGE)], [RetrievedRef(1, "d", chunk)], MatchParams(threshold=0.7)
    ).found_ranks == [None]


def test_multiple_passages_found_independently():
    p2 = "returns are due within twenty one days from the end of each quarter"
    gold = [GoldRef("d", PASSAGE), GoldRef("d", p2)]
    ret = [
        RetrievedRef(1, "d", "noise words only here"),
        RetrievedRef(2, "d", p2),
        RetrievedRef(3, "d", PASSAGE),
    ]
    assert judge_ranking(gold, ret).found_ranks == [3, 2]


def test_longest_common_run():
    assert longest_common_run(["a", "b", "c", "d"], ["x", "b", "c", "d", "y"]) == 3
    assert longest_common_run([], ["a"]) == 0


def test_any_doc_counts_entity_twin():
    # the same paragraph issued verbatim in a twin Direction for another entity type
    gold = [GoldRef("md-banks", PASSAGE)]
    ret = [RetrievedRef(1, "md-nbfc", "Twin: " + PASSAGE), RetrievedRef(2, "md-banks", PASSAGE)]
    strict = judge_ranking(gold, ret)
    anyd = judge_ranking(gold, ret, any_doc=True)
    assert strict.found_ranks == [2] and strict.chunk_relevant == [False, True]
    assert anyd.found_ranks == [1] and anyd.chunk_relevant == [True, True]
