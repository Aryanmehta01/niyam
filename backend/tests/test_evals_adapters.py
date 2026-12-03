"""PipelineBackend against stand-ins shaped like the retrieval/generation contract (no DB, no models)."""

from dataclasses import dataclass, field
from datetime import date
from types import SimpleNamespace

import pytest

from niyam.evals import adapters
from niyam.evals.adapters import PipelineBackend
from niyam.evals.fixtures import sample_corpus, write_sample_golden
from niyam.evals.golden import load_golden
from niyam.evals.runner import RunOptions, run_ablation
from niyam.types import Hit


def _hit(i, doc, text, score, rank):
    return Hit(i, doc, "t", "faq", None, date(2024, 1, 1), "u", [], text, score, rank)


@dataclass
class _Result:
    results: list
    timings_ms: dict
    top_score: float | None
    top_rerank_score: float | None


@dataclass
class _Answer:
    abstained: bool
    abstain_reason: str | None
    answer_markdown: str
    citations: list
    context: list
    top_score: float | None
    timings_ms: dict = field(default_factory=dict)
    model: str = "m"
    usage: dict = field(default_factory=dict)


def _install(monkeypatch, *, reason=None):
    calls = []

    async def retrieve(
        question, config=None, top_k=None, filters=None, *, dedupe=True, max_per_document=None
    ):
        calls.append((config, top_k, dedupe, max_per_document))
        c = sample_corpus().all_chunks()
        hits = [_hit(ch.id, ch.document_id, ch.text, 1.0 / (r + 1), r + 1) for r, ch in enumerate(c[:top_k])]
        return _Result(hits, {"total": 5.0}, 1.0, 2.0 if config == "hybrid_rerank" else None)

    async def close_retrieval():
        calls.append("closed")

    async def answer(question, config=None, *, filters=None, top_k=None, llm=None, abstain_threshold=None):
        assert abstain_threshold == float("-inf")
        ctx = [_hit(101, "sample-md-1", "These Directions shall be called the Sample Directions", 3.0, 1)]
        cit = [SimpleNamespace(marker=1, chunk_id=101, quote="shall be called the Sample Directions")]
        return _Answer(reason is not None, reason, "x [1]", [] if reason else cit, ctx, 2.0)

    monkeypatch.setattr(adapters.PipelineBackend, "__init__", lambda self: None)
    b = PipelineBackend()
    b._pipeline = SimpleNamespace(retrieve=retrieve, close_retrieval=close_retrieval)
    b._llm = object()
    monkeypatch.setattr(b, "models", lambda: {"embedding": "e", "reranker": "r", "llm": "l"})
    import niyam.generation.answer as gen

    monkeypatch.setattr(gen, "answer", answer)
    return b, calls


async def test_pipeline_adapter_calls_raw_ranking(monkeypatch):
    b, calls = _install(monkeypatch)
    r = await b.retrieve("q", "hybrid_rerank")
    assert calls == [("hybrid_rerank", 10, False, 0)]
    assert r.top_rerank_score == 2.0 and len(r.hits) == 10 and r.hits[0].rank == 1
    a = await b.answer("q", "dense")
    assert a.citations == [{"marker": 1, "chunk_id": 101, "quote": "shall be called the Sample Directions"}]
    await b.close()
    assert calls[-1] == "closed"


async def test_llm_unavailable_marks_run_partial(monkeypatch, tmp_path):
    b, _ = _install(monkeypatch, reason="llm_unavailable")
    gs = load_golden(write_sample_golden(tmp_path / "golden_vsample.jsonl"))
    run = await run_ablation(
        gs,
        b,
        RunOptions(configs=["dense"], answers=True, n_boot=50),
        corpus_counts=None,
        judge=None,
        log=lambda m: None,
    )
    assert run["status"] == "partial" and "LLM unavailable" in run["status_reason"]
    # no fake abstentions leak into the metrics
    assert run["configs"]["dense"]["answers"]["n"] == 0


@pytest.mark.parametrize("cfg", ["dense", "hybrid_rerank"])
async def test_pipeline_run_retrieval_only(monkeypatch, tmp_path, cfg):
    b, _ = _install(monkeypatch)
    gs = load_golden(write_sample_golden(tmp_path / "golden_vsample.jsonl"))
    run = await run_ablation(
        gs,
        b,
        RunOptions(configs=[cfg], n_boot=50),
        corpus_counts={"documents": 3, "chunks": 11},
        judge=None,
        log=lambda m: None,
    )
    assert (
        run["mode"] == "retrieval_only"
        and run["configs"][cfg]["retrieval"]["recall_at_10"]["value"] is not None
    )


async def test_model_output_invalid_is_a_failed_answer(monkeypatch, tmp_path):
    b, _ = _install(monkeypatch, reason="model_output_invalid")
    gs = load_golden(write_sample_golden(tmp_path / "golden_vsample.jsonl"))
    run = await run_ablation(
        gs,
        b,
        RunOptions(configs=["dense"], answers=True, n_boot=50),
        corpus_counts=None,
        judge=None,
        log=lambda m: None,
    )
    a = run["configs"]["dense"]["answers"]
    assert run["status"] == "complete"  # not an outage
    assert a["failed"]["n"] == 7 and a["failed"]["rate"] == 1.0
    assert a["n"] == 0 and a["abstention"]["n_abstained"] == 0  # not an abstention
    pq = run["per_question"][0]["per_config"]["dense"]["answer"]
    assert pq["failed"] is True and pq["abstained"] is False


async def test_cache_only_llm_replays_hits_and_refuses_misses(tmp_path):
    from niyam.evals.adapters import _make_cache_only
    from niyam.generation.llm import DiskCache, FakeLLM, LLMUnavailable

    warm = FakeLLM("fake-model", cache=DiskCache(tmp_path))
    first = await warm.complete("cached prompt")
    cold = FakeLLM("fake-model", cache=DiskCache(tmp_path))
    _make_cache_only(cold)
    again = await cold.complete("cached prompt")
    assert again.text == first.text and again.cached
    with pytest.raises(LLMUnavailable, match="cache-only"):
        await cold.complete("never seen")
