"""Entity filter, superseded-version exclusion and the twin cap."""

from __future__ import annotations

import json
from datetime import date

import psycopg
import pytest

from niyam.config import get_settings
from niyam.generation.prompt import SYSTEM_PROMPT, build_prompt
from niyam.retrieval import pipeline
from niyam.retrieval.dedupe import is_twin, select_context, twin_cap_setting
from niyam.retrieval.filters import Filters
from niyam.retrieval.pipeline import RetrievedHit, hit_to_dict, retrieve
from tests.fixtures.seed import seed_env, seeded  # noqa: F401 - pytest fixtures

CONFIGS = ["dense", "bm25", "hybrid", "hybrid_rerank"]
KYC_Q = "How often must KYC be updated for high risk customers?"
OMBUDSMAN_Q = "Who can be appointed as Internal Ombudsman and for what tenure?"

PROVISION = (
    "However, the {who} shall carry out periodic updation at least once in every two years for high-risk "
    "customers, once in every eight years for medium risk customers and once in every ten years for low "
    "risk customers from the date of opening of the account or the last KYC updation. The policy on "
    "periodic updation shall be approved by the Board and reviewed at least annually by the {who}."
)


def hit(
    chunk_id: int, doc: str, text: str, entity: str | None = None, issued: str = "2025-11-28"
) -> RetrievedHit:
    return RetrievedHit(
        chunk_id=chunk_id,
        document_id=doc,
        title=f"Directions for {entity or 'all'}",
        source_type="master_direction",
        department=None,
        issued_on=date.fromisoformat(issued),
        url="https://example.invalid/" + doc,
        heading_path=["Chapter VI", "E. On-going Due Diligence"],
        text=text,
        score=1.0 / chunk_id,
        rank=chunk_id,
        entity=entity,
    )


# ---- twins (pure) -------------------------------------------------------------------------------
def test_twin_cap_keeps_the_two_best_copies_of_one_provision():
    entities = [
        "Commercial Banks",
        "Non-Banking Financial Companies",
        "Payments Banks",
        "Regional Rural Banks",
    ]
    words = ["bank", "NBFC", "bank", "RRB"]
    hits = [
        hit(i + 1, f"d{i}", PROVISION.format(who=w), e)
        for i, (e, w) in enumerate(zip(entities, words, strict=True))
    ]
    hits.append(
        hit(
            5,
            "d5",
            "Small accounts may be opened with a self-attested photograph and are subject to limits.",
            None,
        )
    )
    assert is_twin(hits[0], hits[1]) and not is_twin(hits[0], hits[4])
    kept = select_context(hits, 8, dedupe=False, twin_cap=2)
    assert [h.chunk_id for h in kept] == [1, 2, 5] and [h.rank for h in kept] == [1, 2, 3]
    assert kept[0].entity == "Commercial Banks"  # the extra field survives the copy
    assert [h.chunk_id for h in select_context(hits, 8, dedupe=False, twin_cap=0)] == [1, 2, 3, 4, 5]
    assert [h.chunk_id for h in select_context(hits, 8, dedupe=False, twin_cap=1)] == [1, 5]


def test_same_wording_with_a_different_amount_or_period_is_not_a_twin():
    a = hit(1, "a", PROVISION.format(who="bank"))
    different_period = hit(
        2, "b", PROVISION.format(who="NBFC").replace("every two years", "every three years")
    )
    assert not is_twin(a, different_period)
    nof = "A company shall have a minimum net owned fund of {x} before it commences the business of lending, and shall maintain it at all times thereafter."
    assert not is_twin(hit(3, "c", nof.format(x="₹10 crore")), hit(4, "d", nof.format(x="₹2 crore")))
    assert is_twin(hit(3, "c", nof.format(x="₹10 crore")), hit(4, "d", nof.format(x="₹10 crore")))
    # the same document is never its own twin, and a short excerpt of a long chunk is not one either
    assert not is_twin(a, hit(5, "a", a.text))
    assert not is_twin(a, hit(6, "e", " ".join(a.text.split()[:14])))
    kept = select_context(
        [a, different_period, hit(7, "f", PROVISION.format(who="RRB"))], 8, dedupe=False, twin_cap=1
    )
    assert [h.chunk_id for h in kept] == [1, 2]


def test_twin_cap_setting_reads_the_environment(monkeypatch):
    monkeypatch.delenv("CONTEXT_TWIN_CAP", raising=False)
    default = twin_cap_setting()
    assert default == getattr(get_settings(), "context_twin_cap", 2)
    if not hasattr(get_settings(), "context_twin_cap"):
        monkeypatch.setenv("CONTEXT_TWIN_CAP", "0")
        assert twin_cap_setting() == 0


# ---- filters (pure) -----------------------------------------------------------------------------
def test_filter_sql_and_dict():
    default_sql, default_params = Filters().sql("d")
    assert "superseded_by" in default_sql and default_params == []
    assert not Filters().is_empty and Filters(include_superseded=True).is_empty
    assert Filters(include_superseded=True).sql("d") == ("", [])
    flt = Filters.coerce({"entity": "Commercial Banks", "source_type": None, "include_superseded": None})
    sql, params = flt.sql("d")
    assert "meta->>'entity'" in sql and "= ''" in sql and params == [["commercial banks"]]
    assert flt.to_dict() == {"entity": ["Commercial Banks"]}
    assert Filters(include_superseded=True).to_dict() == {"include_superseded": True}


# ---- prompt -------------------------------------------------------------------------------------
def test_prompt_shows_entity_and_date_and_tells_the_model_how_to_handle_conflicts():
    old = hit(
        1,
        "n-old",
        "Hedging is permitted up to USD 100 million without evidence of exposure.",
        None,
        "2024-01-05",
    )
    new = hit(
        2,
        "n-new",
        "Hedging is permitted up to USD 5 million without evidence of exposure.",
        "Commercial Banks",
        "2026-10-10",
    )
    prompt = build_prompt("What is the hedging threshold?", [old, new])
    assert 'issued="2024-01-05"' in prompt and 'issued="2026-10-10"' in prompt
    assert prompt.count("applies_to=") == 1 and 'applies_to="Commercial Banks"' in prompt
    assert "later-dated source" in SYSTEM_PROMPT and "never blend" in SYSTEM_PROMPT
    assert "applies_to" in SYSTEM_PROMPT and "entity type" in SYSTEM_PROMPT
    assert hit_to_dict(new)["entity"] == "Commercial Banks" and hit_to_dict(old)["superseded_by"] is None


# ---- on the seed database -----------------------------------------------------------------------
def _set_meta(patches: dict[str, dict]) -> None:
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        for doc_id, patch in patches.items():
            conn.execute(
                "UPDATE documents SET meta = (meta - 'entity' - 'superseded_by') || %s::jsonb WHERE id = %s",
                (json.dumps(patch), doc_id),
            )
    pipeline._index_checked_at = 0.0  # the next query re-checks the BM25 index against the tables


@pytest.fixture
async def tagged(seeded):  # noqa: F811
    """KYC direction addressed to Commercial Banks, PPI direction to another entity, and the 2023
    ombudsman circular marked as superseded by the 2024 one. Restored afterwards."""
    docs = ["seed-md-kyc", "seed-md-ppi", "seed-mc-ombudsman-2023"]
    _set_meta(
        {
            "seed-md-kyc": {"entity": "Commercial Banks"},
            "seed-md-ppi": {"entity": "Payment System Operators"},
            "seed-mc-ombudsman-2023": {"superseded_by": "seed-mc-ombudsman-2024"},
        }
    )
    try:
        yield seeded
    finally:
        _set_meta({d: {} for d in docs})
        await retrieve("restore the index", "bm25")


@pytest.mark.db
@pytest.mark.parametrize("config", CONFIGS)
async def test_entity_filter_keeps_that_entity_and_documents_without_one(tagged, config):
    everything = await retrieve("KYC periodic updation prepaid payment instrument limit", config, top_k=20)
    assert {"seed-md-kyc", "seed-md-ppi"} <= {h.document_id for h in everything.results}
    banks = await retrieve(
        "KYC periodic updation prepaid payment instrument limit ombudsman remittance",
        config,
        top_k=20,
        filters={"entity": "commercial banks"},
    )
    docs = {h.document_id for h in banks.results}
    assert "seed-md-kyc" in docs and "seed-md-ppi" not in docs
    assert docs - {"seed-md-kyc"}, "documents with no entity must still be returned"
    for hits in banks.stages.values():
        assert "seed-md-ppi" not in {h.document_id for h in hits}
    assert {h.entity for h in banks.results} == {"Commercial Banks", None}
    assert banks.filters.to_dict() == {"entity": ["commercial banks"]}


@pytest.mark.db
@pytest.mark.parametrize("config", CONFIGS)
async def test_superseded_versions_are_excluded_by_default_in_every_arm(tagged, config):
    # exactly the call the eval makes: defaults, no de-duplication, no caps
    raw = await retrieve(OMBUDSMAN_Q, config, top_k=10, dedupe=False, max_per_document=0)
    assert "seed-mc-ombudsman-2024" in {h.document_id for h in raw.results}
    for hits in [raw.results, *raw.stages.values()]:
        assert "seed-mc-ombudsman-2023" not in {h.document_id for h in hits}
    old = await retrieve(
        OMBUDSMAN_Q, config, top_k=10, dedupe=False, max_per_document=0, include_superseded=True
    )
    by_doc = {h.document_id: h for h in old.results}
    assert by_doc["seed-mc-ombudsman-2023"].superseded_by == "seed-mc-ombudsman-2024"
    assert by_doc["seed-mc-ombudsman-2024"].superseded_by is None
    assert old.filters.to_dict() == {"include_superseded": True}


@pytest.mark.db
async def test_caps_do_not_touch_the_ranking_the_eval_measures(seeded, monkeypatch):  # noqa: F811
    raw = await retrieve(OMBUDSMAN_Q, "hybrid_rerank", top_k=10, dedupe=False, max_per_document=0)
    assert [h.chunk_id for h in raw.results] == [h.chunk_id for h in raw.stages["reranked"][:10]]
    monkeypatch.setenv("CONTEXT_TWIN_CAP", "1")
    again = await retrieve(OMBUDSMAN_Q, "hybrid_rerank", top_k=10, dedupe=False, max_per_document=0)
    assert [h.chunk_id for h in again.results] == [h.chunk_id for h in raw.results]
    # in context selection, the 2023 and 2024 circulars are twins: near-duplicate removal off, cap 1
    no_cap = await retrieve(OMBUDSMAN_Q, "hybrid_rerank", top_k=10, twin_cap=0)
    assert [
        h.chunk_id for h in (await retrieve(OMBUDSMAN_Q, "hybrid_rerank", top_k=10, twin_cap=5)).results
    ] == [h.chunk_id for h in no_cap.results]


@pytest.mark.db
async def test_rerank_top_n_argument_limits_the_candidates(seeded):  # noqa: F811
    five = await retrieve(KYC_Q, "hybrid_rerank", top_k=10, dedupe=False, max_per_document=0, rerank_top_n=5)
    assert len(five.stages["reranked"]) == 5
    fused_top = {h.chunk_id for h in five.stages["fused"][:5]}
    assert {h.chunk_id for h in five.stages["reranked"]} == fused_top
    default = await retrieve(KYC_Q, "hybrid_rerank", top_k=10, dedupe=False, max_per_document=0)
    assert len(default.stages["reranked"]) == min(get_settings().rerank_top_n, len(default.stages["fused"]))
    with pytest.raises(ValueError):
        await retrieve(KYC_Q, "hybrid_rerank", rerank_top_n=0)
