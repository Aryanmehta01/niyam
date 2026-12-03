"""The four retrieval configs end to end on the synthetic seed corpus (real embedding model, real Postgres)."""

from __future__ import annotations

import json

import pytest

from niyam.config import get_settings
from niyam.retrieval import lexical
from niyam.retrieval.filters import Filters
from niyam.retrieval.pipeline import StageEvent, iter_retrieve, retrieve
from tests.fixtures.seed import seed_env, seeded  # noqa: F401 - pytest fixtures

pytestmark = pytest.mark.db

KYC_Q = "How often must KYC be updated for high risk customers?"
EXPECTED_STAGES = {
    "dense": ["dense"],
    "bm25": ["bm25"],
    "hybrid": ["bm25", "dense", "fused"],
    "hybrid_rerank": ["bm25", "dense", "fused", "reranked"],
}


@pytest.mark.parametrize("config", list(EXPECTED_STAGES))
async def test_each_config_runs_its_stages_and_finds_the_passage(seeded, config):  # noqa: F811
    result = await retrieve(KYC_Q, config, top_k=5)
    assert result.config == config
    assert list(result.stages) == EXPECTED_STAGES[config]
    top = result.results[0]
    assert top.document_id == "seed-md-kyc" and top.heading_path[-1].startswith("22.")
    assert [h.rank for h in result.results] == list(range(1, len(result.results) + 1))
    assert set(top.ranks) == set(EXPECTED_STAGES[config])
    for stage in EXPECTED_STAGES[config]:
        assert (
            result.timings_ms[
                stage
                if stage not in ("fused", "reranked")
                else {"fused": "fuse", "reranked": "rerank"}[stage]
            ]
            >= 0
        )
    assert result.timings_ms["total"] > 0
    scores = [h.score for h in result.stages[EXPECTED_STAGES[config][-1]]]
    assert scores == sorted(scores, reverse=True)
    assert (result.top_rerank_score is not None) == (config == "hybrid_rerank")
    json.dumps(result.to_dict())  # JSON-ready


async def test_rerank_separates_relevant_from_irrelevant(seeded):  # noqa: F811
    relevant = await retrieve(KYC_Q, "hybrid_rerank")
    unrelated = await retrieve("What is the capital of France?", "hybrid_rerank")
    assert relevant.top_rerank_score > 0 > unrelated.top_rerank_score


async def test_stage_events_arrive_in_contract_order(seeded):  # noqa: F811
    names, last = [], None
    async for item in iter_retrieve(KYC_Q, "hybrid_rerank"):
        if isinstance(item, StageEvent):
            names.append(item.name)
            assert item.ms >= 0 and item.hits
        last = item
    assert names == ["bm25", "dense", "fused", "reranked"]
    assert not isinstance(last, StageEvent)


async def test_context_dedupes_reissued_paragraph_and_caps_per_document(seeded):  # noqa: F811
    question = "Who can be appointed as Internal Ombudsman and for what tenure?"
    context = await retrieve(question, "hybrid_rerank", top_k=8)
    appointment = [h for h in context.results if h.heading_path[-1] == "5.1 Appointment"]
    assert len(appointment) == 1  # the 2023 and 2024 circulars carry the identical paragraph
    raw = await retrieve(question, "hybrid_rerank", top_k=8, dedupe=False, max_per_document=0)
    assert len([h for h in raw.results if h.heading_path[-1] == "5.1 Appointment"]) == 2

    capped = await retrieve(
        "KYC customer due diligence records periodic updation small accounts", "hybrid", top_k=8
    )
    per_doc: dict[str, int] = {}
    for h in capped.results:
        per_doc[h.document_id] = per_doc.get(h.document_id, 0) + 1
    assert max(per_doc.values()) <= get_settings().max_chunks_per_document
    uncapped = await retrieve(
        "KYC customer due diligence records periodic updation small accounts",
        "hybrid",
        top_k=8,
        max_per_document=0,
    )
    assert (
        sum(1 for h in uncapped.results if h.document_id == "seed-md-kyc")
        > get_settings().max_chunks_per_document
    )


@pytest.mark.parametrize("config", list(EXPECTED_STAGES))
async def test_filters_apply_to_every_arm(seeded, config):  # noqa: F811
    result = await retrieve(
        "fees and the cooling-off period",
        config,
        top_k=20,
        filters={"source_type": ["faq", "notification"], "issued_from": "2023-01-01"},
    )
    assert result.results and {h.document_id for h in result.results} == {"seed-faq-digital-lending"}
    for hits in result.stages.values():
        assert {h.document_id for h in hits} <= {"seed-faq-digital-lending"}
    by_dept = await retrieve("reporting", config, filters=Filters(department="foreign exchange department"))
    assert {h.document_id for h in by_dept.results} == {"seed-notif-lrs"}
    nothing = await retrieve("reporting", config, filters={"issued_to": "1990-01-01"})
    assert nothing.results == [] and nothing.top_score is None


async def test_invalid_input(seeded):  # noqa: F811
    with pytest.raises(ValueError):
        await retrieve("x", "semantic")
    with pytest.raises(ValueError):
        await retrieve("   ", "dense")
    with pytest.raises(ValueError):
        await retrieve("x", "dense", top_k=0)


async def test_bm25_persist_reload_and_staleness(seeded, tmp_path):  # noqa: F811
    index = lexical.Bm25sIndex(tmp_path / "bm25")
    assert await index.is_stale()
    await index.build()
    assert not await index.is_stale() and index.built_at is not None
    first = index.search_sync("cooling-off period digital loan", 5)
    assert first and first[0][1] > 0

    reloaded = lexical.Bm25sIndex(tmp_path / "bm25")
    await reloaded.ensure_ready()  # loads from disk: same fingerprint
    assert reloaded.built_at == index.built_at
    assert reloaded.search_sync("cooling-off period digital loan", 5) == first

    meta_path = tmp_path / "bm25" / lexical._META
    meta = json.loads(meta_path.read_text())
    meta["fingerprint"]["chunks"] += 1  # pretend the corpus changed since the build
    meta_path.write_text(json.dumps(meta))
    stale = lexical.Bm25sIndex(tmp_path / "bm25")
    assert await stale.is_stale()
    await stale.ensure_ready()  # rebuilds
    assert not await stale.is_stale() and stale.built_at > index.built_at

    assert index.search_sync("zzzz qqqq", 5) == []  # no known term
    assert index.search_sync("the of and", 5) == []  # stop words only


async def test_pg_fts_backend_implements_the_same_interface(seeded):  # noqa: F811
    fts = lexical.PgFtsIndex()
    await fts.ensure_ready()
    hits = await fts.search(KYC_Q, 5, Filters())
    assert hits and all(score > 0 for _, score in hits)
    bm25 = await lexical.get_lexical_index().search(KYC_Q, 5, Filters())
    assert hits[0][0] == bm25[0][0]  # both put the periodic-updation paragraph first
    filtered = await fts.search("fees borrower", 10, Filters(source_type="faq"))
    assert filtered and len(filtered) <= 3
    assert await fts.search("the of and", 5, Filters()) == []


async def test_pg_fts_selected_by_setting(seeded, monkeypatch):  # noqa: F811
    from niyam.config import get_settings

    monkeypatch.setenv("LEXICAL_BACKEND", "pg_fts")
    get_settings.cache_clear()
    try:
        result = await retrieve(KYC_Q, "bm25", top_k=3)
        assert lexical.get_lexical_index().name == "pg_fts"
        assert result.results[0].heading_path[-1].startswith("22.")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
