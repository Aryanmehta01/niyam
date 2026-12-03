"""Pure-Python retrieval pieces: fusion, filters, de-duplication and the per-document cap."""

from __future__ import annotations

from datetime import date

import pytest

from niyam.retrieval.dedupe import near_duplicate, select_context
from niyam.retrieval.filters import Filters
from niyam.retrieval.fusion import rrf
from niyam.types import Hit


def hit(chunk_id: int, doc: str, text: str, score: float = 1.0) -> Hit:
    return Hit(
        chunk_id=chunk_id,
        document_id=doc,
        title=doc,
        source_type="faq",
        department=None,
        issued_on=None,
        url="u",
        heading_path=[],
        text=text,
        score=score,
        rank=chunk_id,
    )


def test_rrf_hand_computed():
    fused = dict(rrf({"bm25": [1, 2, 3], "dense": [3, 1, 4]}, k=60))
    assert fused[1] == pytest.approx(1 / 61 + 1 / 62)
    assert fused[3] == pytest.approx(1 / 63 + 1 / 61)
    assert fused[2] == pytest.approx(1 / 62)
    assert fused[4] == pytest.approx(1 / 63)


def test_rrf_order_and_tie_break():
    # 1 and 3 tie on score (ranks 1+2 vs 2+1... here 1+2 and 3+1): the better single rank wins, then the id
    assert [i for i, _ in rrf({"a": [1, 2, 3], "b": [3, 1, 4]})] == [1, 3, 2, 4]
    assert [i for i, _ in rrf({"a": [7, 5], "b": [5, 7]})] == [5, 7]  # full tie -> lower id first


def test_rrf_single_list_keeps_order_and_ignores_repeats():
    assert [i for i, _ in rrf({"a": [9, 8, 9, 7]})] == [9, 8, 7]
    assert rrf({"a": [], "b": []}) == []


def test_rrf_k_changes_how_much_the_top_rank_dominates():
    lists = {"a": [1, 2], "b": [3, 2]}  # 2 is second in both, 1 and 3 are first in one
    assert rrf(lists, k=60)[0][0] == 2  # 2/62 > 1/61
    assert rrf(lists, k=0)[0][0] in (1, 3)  # 1/1 > 2/2 is false -> equal; tie broken by best rank: 1 or 3
    assert rrf(lists, k=0)[0][1] == pytest.approx(1.0)


def test_filters_coerce_and_sql():
    f = Filters.coerce(
        {"source_type": "faq", "department": ["Dept A"], "issued_from": "2023-01-01", "issued_to": None}
    )
    assert f.source_type == ["faq"] and f.issued_from == date(2023, 1, 1) and not f.is_empty
    where, params = f.sql("d")
    assert where == (
        " AND d.source_type = ANY(%s) AND lower(d.department) = ANY(%s) AND d.issued_on >= %s"
        " AND coalesce(d.meta->>'superseded_by', '') = ''"
    )
    assert params == [["faq"], ["dept a"], date(2023, 1, 1)]
    assert f.to_dict() == {"source_type": ["faq"], "department": ["Dept A"], "issued_from": "2023-01-01"}


def test_filters_empty():
    everything = Filters.coerce({"include_superseded": True})
    assert everything.is_empty and everything.sql() == ("", [])
    assert Filters(source_type="", department=[], include_superseded=True).is_empty
    assert not Filters.coerce(None).is_empty  # superseded versions are excluded by default
    with pytest.raises(ValueError):
        Filters(issued_from="not-a-date")


PARA = (
    "Every bank having ten or more banking outlets shall appoint an Internal Ombudsman with at least seven "
    "years of experience in banking, regulation or consumer protection, for a fixed term of three to five years."
)


def test_near_duplicate():
    assert near_duplicate(PARA, PARA.upper().replace("  ", " "))
    assert near_duplicate(PARA, PARA.replace("seven", "eight"))  # re-issued with a one-word change
    assert not near_duplicate(PARA, PARA + " " + PARA[::-1])  # far longer: not the same passage
    assert not near_duplicate(PARA, "A small account may be opened where credits do not exceed one lakh.")


def test_overlapping_neighbours_are_not_duplicates():
    a = PARA + " The tenure shall not be extended."
    b = (
        "The tenure shall not be extended. "
        + "A complaint the bank proposes to reject shall be escalated within twenty days. " * 3
    )
    assert not near_duplicate(a, b)


def test_select_context_dedupes_caps_and_reranks():
    hits = [
        hit(1, "A", PARA),
        hit(2, "B", PARA.replace("seven", "eight")),  # duplicate of 1
        hit(3, "A", "alpha " * 30),
        hit(4, "A", "beta " * 30),
        hit(5, "A", "gamma " * 30),  # 4th chunk of A
        hit(6, "C", "delta " * 30),
    ]
    out = select_context(hits, top_k=8, dedupe=True, max_per_document=3)
    assert [h.chunk_id for h in out] == [1, 3, 4, 6]
    assert [h.rank for h in out] == [1, 2, 3, 4]
    assert hits[2].rank == 3  # inputs are not mutated


def test_select_context_raw_ranking_and_top_k():
    hits = [hit(i, "A", PARA) for i in range(1, 6)]
    assert [h.chunk_id for h in select_context(hits, top_k=3, dedupe=False, max_per_document=0)] == [1, 2, 3]
    assert len(select_context(hits, top_k=3, dedupe=True, max_per_document=0)) == 1
