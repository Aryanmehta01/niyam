"""End-to-end: fake backend + fictional golden set -> a run JSON with the SPEC §7 shape."""

import json

import pytest

from niyam.evals import store
from niyam.evals.adapters import FakeBackend, fake_judge_fn
from niyam.evals.fixtures import sample_corpus, write_sample_golden
from niyam.evals.golden import load_golden
from niyam.evals.llm import DiskCache, FakeProvider, JudgeClient, RateLimiter
from niyam.evals.report import render
from niyam.evals.runner import RunOptions, run_ablation
from niyam.evals.sample import draw, write_packets

CONFIGS = ["dense", "bm25", "hybrid", "hybrid_rerank"]


@pytest.fixture
def golden(tmp_path):
    return load_golden(write_sample_golden(tmp_path / "golden_vsample.jsonl"))


async def _run(tmp_path, golden, answers=True, judge=True, reason=None):
    corpus = sample_corpus()
    j = (
        JudgeClient(FakeProvider(fake_judge_fn), DiskCache(tmp_path / "cache"), RateLimiter(10_000))
        if judge
        else None
    )
    opts = RunOptions(
        configs=CONFIGS,
        label="t",
        answers=answers,
        answer_configs=["dense", "hybrid_rerank"],
        n_boot=200,
        fake=True,
    )
    return await run_ablation(
        golden,
        FakeBackend(corpus),
        opts,
        corpus_counts=corpus.counts(),
        judge=j,
        llm_unavailable_reason=reason,
        log=lambda m: None,
    )


async def test_run_json_shape(tmp_path, golden):
    run = await _run(tmp_path, golden)
    for k in (
        "id",
        "created_at",
        "label",
        "git_sha",
        "corpus",
        "models",
        "golden",
        "configs",
        "per_question",
    ):
        assert k in run
    assert run["status"] == "complete" and run["mode"] == "answers" and run["fake"] is True
    assert run["golden"] == {
        "version": "vsample",
        "n": 7,
        "n_answerable": 5,
        "by_type": {
            "factual": 1,
            "numeric": 1,
            "procedural": 1,
            "definition": 1,
            "multi_passage": 1,
            "unanswerable": 2,
        },
    }
    assert set(run["configs"]) == set(CONFIGS)
    r = run["configs"]["bm25"]["retrieval"]
    assert set(r) == {"recall_at_1", "recall_at_5", "recall_at_10", "hit_at_5", "mrr_at_10", "ndcg_at_10"}
    for e in r.values():
        assert e["n"] == 5 and e["ci_low"] <= e["value"] <= e["ci_high"]
    assert set(run["configs"]["dense"]["latency_ms"]) >= {"p50", "p95"}
    a = run["configs"]["hybrid_rerank"]["answers"]
    assert {"faithfulness", "answer_correctness", "citation_precision", "abstention"} <= set(a)
    assert "answers" not in run["configs"]["bm25"]
    # 4 configs -> 6 pairs x 6 metrics
    assert len(run["comparisons"]) == 36
    pq = run["per_question"][0]["per_config"]["hybrid_rerank"]
    assert {"ranks_of_gold", "recall_at_5", "rr", "retrieved", "answer", "abstained"} <= set(pq)
    assert {"chunk_id", "document_id", "rank", "relevant"} <= set(pq["retrieved"][0])
    assert run["calibration"]["abstain_threshold"] is not None and run["calibration"]["curve"]
    json.dumps(run)  # serialisable


async def test_bm25_finds_lexical_gold(tmp_path, golden):
    run = await _run(tmp_path, golden, answers=False)
    pq = {q["id"]: q["per_config"]["bm25"] for q in run["per_question"]}
    assert pq["s001"]["ranks_of_gold"][0] <= 3  # shares "demo deposit account" with the gold chunk
    # the straddling passage (neither chunk >= 60%) is found once both pieces are in the list ...
    s3 = pq["s003"]
    assert s3["ranks_of_gold"][0] is not None
    # ... and no retrieved chunk is individually 'relevant' for it
    assert not any(r["relevant"] for r in s3["retrieved"])
    assert pq["s006"]["ranks_of_gold"] == [] and pq["s006"]["recall_at_5"] is None


async def test_degrades_to_retrieval_only(tmp_path, golden):
    run = await _run(tmp_path, golden, answers=True, judge=False, reason="no GEMINI_API_KEY")
    assert run["mode"] == "retrieval_only" and run["answers_skipped_reason"] == "no GEMINI_API_KEY"
    assert all("answers" not in c for c in run["configs"].values())
    assert run["calibration"] is not None and not run["calibration"]["uses_llm_abstentions"]


async def test_store_and_headline(tmp_path, golden):
    run = await _run(tmp_path, golden, answers=False)
    store.save_run(run, tmp_path)
    assert store.list_runs(tmp_path)[0]["id"] == run["id"]
    assert store.load_run("../etc/passwd", tmp_path) is None
    with pytest.raises(ValueError, match="fake"):
        store.mark_headline(run["id"], tmp_path)
    run2 = dict(run, fake=False, id=run["id"] + "-real")
    store.save_run(run2, tmp_path)
    store.mark_headline(run2["id"], tmp_path)
    assert store.latest_run(tmp_path)["id"] == run2["id"]
    assert [r["headline"] for r in store.list_runs(tmp_path) if r["id"] == run2["id"]] == [True]


async def test_report_markdown(tmp_path, golden):
    md = render(await _run(tmp_path, golden))
    assert "SAMPLE DATA" in md and "| `hybrid_rerank` |" in md and "vs `dense`" in md and "faithfulness" in md


def test_sampler_is_seeded_and_stratified(tmp_path):
    corpus = sample_corpus()
    a, meta = draw(corpus, 6, seed=7, min_tokens=20)
    b, _ = draw(corpus, 6, seed=7, min_tokens=20)
    assert [c.chunk.id for c in a] == [c.chunk.id for c in b]
    assert {c.doc.source_type for c in a} == {"master_direction", "master_circular", "faq"}
    meta = write_packets(corpus, tmp_path / "packets", 4, seed=7, min_tokens=20)
    files = sorted(p.name for p in (tmp_path / "packets").iterdir())
    assert "manifest.json" in files and "p001.json" in files and "p001.md" in files
    p = json.loads((tmp_path / "packets" / "p001.json").read_text())
    assert {"document", "chunk", "neighbours", "template", "stratum"} <= set(p)
    assert meta["n_drawn"] == 4


def test_parse_variant():
    from niyam.evals.adapters import parse_variant

    assert parse_variant("hybrid_rerank") == ("hybrid_rerank", {})
    assert parse_variant("hybrid_rerank@top_n=20") == ("hybrid_rerank", {"rerank_top_n": 20})
    with pytest.raises(ValueError):
        parse_variant("hybrid_rerank@bogus=1")


async def test_variant_and_any_doc_fields(tmp_path, golden):
    corpus = sample_corpus()
    j = JudgeClient(FakeProvider(fake_judge_fn), DiskCache(tmp_path / "cache"), RateLimiter(10_000))
    v = "hybrid_rerank@top_n=5"
    opts = RunOptions(configs=[*CONFIGS, v], answers=True, n_boot=100, fake=True)
    run = await run_ablation(
        golden, FakeBackend(corpus), opts, corpus_counts=corpus.counts(), judge=j, log=lambda m: None
    )
    assert run["settings"]["variants"] == {v: {"rerank_top_n": 5}}
    assert "answers" not in run["configs"][v]  # variants are retrieval-only
    c = run["configs"][v]
    assert set(c["retrieval_any_doc"]) == set(c["retrieval"])
    assert {"passages_missed", "found_in_other_document", "share", "k"} <= set(c["wrong_document"])
    # any-doc matching can only find more, never less
    for name, cc in run["configs"].items():
        assert cc["retrieval_any_doc"]["recall_at_10"]["value"] >= cc["retrieval"]["recall_at_10"]["value"], (
            name
        )
    pq = run["per_question"][0]["per_config"][v]
    assert {"ranks_of_gold_any_doc", "recall_at_5_any_doc", "rr_any_doc"} <= set(pq)
    assert "relevant_any_doc" in pq["retrieved"][0]
    md = render(run)
    assert "any doc" in md and f"`{v}`" in md


async def test_partial_judge_is_labelled(tmp_path, golden):
    corpus = sample_corpus()
    j = JudgeClient(
        FakeProvider(fake_judge_fn), DiskCache(tmp_path / "cache"), RateLimiter(10_000), max_calls=3
    )
    opts = RunOptions(
        configs=["bm25", "hybrid_rerank"],
        answers=True,
        answer_configs=["hybrid_rerank"],
        n_boot=50,
        fake=True,
    )
    run = await run_ablation(
        golden, FakeBackend(corpus), opts, corpus_counts=None, judge=j, log=lambda m: None
    )
    assert run["status"] == "partial" and "BudgetExceeded" in run["status_reason"]
    a = run["configs"]["hybrid_rerank"]["answers"]
    assert a["n_generated"] == 7 and a["judge_complete"] is False
    cov = a["judge_coverage"]["faithfulness"]
    assert cov["n_judged"] < cov["n_eligible"] and cov["complete"] is False
    md = render(run)
    assert "**PARTIAL:" in md and "PARTIAL |" in md


async def test_gold_in_context_recorded(tmp_path, golden):
    run = await _run(tmp_path, golden)
    ans = [
        q["per_config"]["hybrid_rerank"]["answer"] for q in run["per_question"] if q["type"] != "unanswerable"
    ]
    assert all("gold_in_context" in a and "gold_in_context_any_doc" in a for a in ans)
