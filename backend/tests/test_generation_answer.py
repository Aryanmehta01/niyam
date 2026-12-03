"""answer(): abstention logic, graceful degradation, the LLM plumbing. Uses the seed DB and the fake LLM."""

from __future__ import annotations

import json
import math
import os

import pytest

from niyam.config import get_settings
from niyam.generation import abstain, llm
from niyam.generation.answer import answer, answer_events
from niyam.generation.prompt import parse_sources
from tests.fixtures.seed import seed_env, seeded  # noqa: F401 - pytest fixtures

KYC_Q = "How often must KYC be updated for high risk customers?"


def scripted(payload):
    """A FakeLLM that answers with `payload(sources)` as JSON."""
    return llm.FakeLLM(responder=lambda prompt, system, schema: json.dumps(payload(parse_sources(prompt))))


def kyc_source(sources):
    return next((cid, text) for cid, text in sources if "Periodic updation shall be carried out" in text)


@pytest.mark.db
async def test_grounded_answer_with_verified_citation(seeded):  # noqa: F811
    def payload(sources):
        cid, _ = kyc_source(sources)
        return {
            "answerable": True,
            "answer": "High risk customers must have their KYC updated at least once every two years [1].",
            "citations": [
                {
                    "source": cid,
                    "quote": "at least once in every two years for high risk customers",
                }
            ],
        }

    ans = await answer(KYC_Q, llm=scripted(payload))
    assert not ans.abstained and ans.abstain_reason is None
    assert ans.answer_markdown.endswith("two years [1].")
    assert len(ans.citations) == 1 and ans.citations[0].document_id == "seed-md-kyc"
    assert (
        ans.citations[0].chunk_id in ans.context_chunk_ids
        and len(ans.context) == len(ans.context_chunk_ids) <= 8
    )
    assert set(ans.timings_ms) == {"bm25", "dense", "fuse", "rerank", "generate", "total"}
    assert ans.usage["input_tokens"] > 0 and ans.model == "fake-1" and ans.top_score > 0
    out = ans.to_dict()
    assert set(out) == {
        "question",
        "config",
        "abstained",
        "abstain_reason",
        "answer_markdown",
        "citations",
        "context_chunk_ids",
        "timings_ms",
        "model",
        "usage",
    }
    assert set(out["citations"][0]) == {
        "marker",
        "chunk_id",
        "document_id",
        "title",
        "heading_path",
        "quote",
        "url",
        "issued_on",
    }
    json.dumps(out)


@pytest.mark.db
async def test_abstains_when_model_says_not_answerable(seeded):  # noqa: F811
    ans = await answer(KYC_Q, llm=scripted(lambda s: {"answerable": False, "answer": "", "citations": []}))
    assert ans.abstained and ans.abstain_reason == "not_answerable"
    assert ans.answer_markdown == abstain.NOT_FOUND_TEXT == "Not found in the indexed RBI documents."
    assert ans.citations == [] and ans.context_chunk_ids


@pytest.mark.db
async def test_abstains_when_no_citation_survives(seeded):  # noqa: F811
    def payload(sources):
        return {
            "answerable": True,
            "answer": "KYC must be updated every month [1].",
            "citations": [
                {
                    "source": sources[0][0],
                    "quote": "KYC shall be updated every month for all customers",
                }
            ],
        }

    ans = await answer(KYC_Q, llm=scripted(payload))
    assert ans.abstained and ans.abstain_reason == "no_verified_citations" and ans.citations == []
    assert ans.raw_answer == "KYC must be updated every month [1]."  # kept for evals, never shown


@pytest.mark.db
async def test_low_retrieval_confidence_skips_the_llm(seeded):  # noqa: F811
    fake = llm.FakeLLM()
    ans = await answer("What is the capital of France?", llm=fake)  # seed env threshold is -3
    assert ans.abstained and ans.abstain_reason == "low_retrieval_confidence"
    assert fake.calls == 0 and ans.timings_ms["generate"] == 0.0 and ans.top_score < -3

    ungated = await answer("What is the capital of France?", llm=fake, abstain_threshold=-math.inf)
    assert fake.calls == 1 and ungated.abstain_reason != "low_retrieval_confidence"

    no_reranker = await answer("What is the capital of France?", "hybrid", llm=llm.FakeLLM())
    assert no_reranker.top_score is None and no_reranker.abstain_reason != "low_retrieval_confidence"

    strict = await answer(KYC_Q, llm=fake, abstain_threshold=100.0)
    assert strict.abstain_reason == "low_retrieval_confidence"


@pytest.mark.db
async def test_llm_outage_still_returns_the_context(seeded):  # noqa: F811
    ans = await answer(KYC_Q, llm=llm.FakeLLM(fail=True))
    assert ans.abstained and ans.abstain_reason == "llm_unavailable"
    assert len(ans.context_chunk_ids) > 0 and ans.context[0].document_id == "seed-md-kyc"
    no_key = await answer(KYC_Q, llm=llm.GeminiLLM(api_key=""))
    assert no_key.abstain_reason == "llm_unavailable" and no_key.context_chunk_ids


@pytest.mark.db
async def test_invalid_model_output_and_no_results(seeded):  # noqa: F811
    broken = await answer(KYC_Q, llm=llm.FakeLLM(responder=lambda *a: "I think the answer is two years."))
    assert broken.abstained and broken.abstain_reason == "model_output_invalid"
    fake = llm.FakeLLM()
    empty = await answer(KYC_Q, llm=fake, filters={"issued_to": "1990-01-01"})
    assert empty.abstain_reason == "no_results" and empty.context_chunk_ids == [] and fake.calls == 0


@pytest.mark.db
async def test_event_order_and_streamed_tokens(seeded):  # noqa: F811
    kinds, tokens, final = [], [], None
    async for kind, payload in answer_events(KYC_Q, llm=llm.FakeLLM(chunk_chars=7)):
        kinds.append(kind)
        if kind == "token":
            tokens.append(payload)
        if kind == "final":
            final = payload
    assert kinds[:5] == ["stage", "stage", "stage", "stage", "context"] and kinds[-1] == "final"
    assert set(kinds[5:-1]) == {"token"} and len(tokens) > 3
    assert not final.abstained and "".join(tokens) == final.raw_answer
    assert final.citations[0].quote in final.context[0].text


# ---- threshold resolution ---------------------------------------------------------------------
def test_threshold_resolution_order(seed_env, monkeypatch):  # noqa: F811
    runs = seed_env["evals_dir"] / "runs"
    calibration = runs / abstain.CALIBRATION_FILE
    try:
        assert abstain.resolve_threshold() == (-3.0, "env")
        monkeypatch.setenv("ABSTAIN_THRESHOLD", "")
        os.environ.pop("ABSTAIN_THRESHOLD")
        get_settings.cache_clear()
        if get_settings().abstain_threshold is not None:
            pytest.skip("ABSTAIN_THRESHOLD is set in the repo .env")
        assert abstain.resolve_threshold() == (abstain.FALLBACK_THRESHOLD, "fallback")
        calibration.write_text(
            json.dumps(
                {"abstain_threshold": 1.25, "reranker_model": get_settings().reranker_model, "run_id": "r1"}
            )
        )
        assert abstain.resolve_threshold() == (1.25, "calibrated")
        calibration.write_text(json.dumps({"abstain_threshold": 1.25, "reranker_model": "some/other-model"}))
        assert abstain.resolve_threshold() == (abstain.FALLBACK_THRESHOLD, "fallback")
        calibration.write_text("{not json")
        assert abstain.resolve_threshold() == (abstain.FALLBACK_THRESHOLD, "fallback")
    finally:
        calibration.unlink(missing_ok=True)
        monkeypatch.undo()
        get_settings.cache_clear()
    assert (
        abstain.below_threshold(None, 5.0) is False
        and abstain.below_threshold(1.0, 5.0)
        and not abstain.below_threshold(5.0, 5.0)
    )


# ---- LLM plumbing ---------------------------------------------------------------------------------
async def test_rate_limiter_spaces_calls():
    limiter = llm.RateLimiter(rpm=3, window_s=0.3)
    waits = [await limiter.acquire() for _ in range(4)]
    assert waits[:3] == [0.0, 0.0, 0.0] and 0.2 < waits[3] < 0.5


async def test_disk_cache_serves_repeat_calls(seed_env, tmp_path):  # noqa: F811
    cached = llm.FakeLLM(cache=llm.DiskCache(tmp_path))
    first = await cached.complete("judge this", system="rubric", json_schema=None)
    second = await cached.complete("judge this", system="rubric", json_schema=None)
    assert cached.calls == 1 and not first.cached and second.cached and second.text == first.text
    await cached.complete("judge this", system="another rubric")
    assert cached.calls == 2  # the key covers the system prompt
    other_model = llm.FakeLLM("fake-2", cache=llm.DiskCache(tmp_path))
    await other_model.complete("judge this", system="rubric")
    assert other_model.calls == 1  # and the model


class Flaky(llm.FakeLLM):
    def __init__(self, failures: int, **kwargs) -> None:
        super().__init__(**kwargs)
        self.failures = failures
        self.attempts = 0

    async def _complete_once(self, *args):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise llm._Retryable("rate limited", retry_after=0.01)
        return await super()._complete_once(*args)

    async def _stream_once(self, *args):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise llm._Retryable("server error 503")
        async for item in super()._stream_once(*args):
            yield item


async def test_retry_then_success_and_exhaustion(seed_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(llm, "wait_random_exponential", lambda **kw: lambda state: 0.0)
    monkeypatch.setattr(llm.asyncio, "sleep", _no_sleep)
    ok = Flaky(2)
    assert (await ok.complete("p")).text.startswith("fake response") and ok.attempts == 3
    dead = Flaky(99, max_attempts=3)
    with pytest.raises(llm.LLMUnavailable):
        await dead.complete("p")
    assert dead.attempts == 3
    streaming = Flaky(1)
    pieces = [p async for p in streaming.stream("p")]
    assert isinstance(pieces[-1], llm.LLMResponse) and streaming.attempts == 2
    with pytest.raises(llm.LLMUnavailable):
        [p async for p in Flaky(99, max_attempts=2).stream("p")]


_real_sleep = llm.asyncio.sleep


async def _no_sleep(_seconds: float) -> None:
    await _real_sleep(0)


def test_factory_and_model_specific_settings(seed_env):  # noqa: F811
    assert isinstance(llm.get_llm(), llm.FakeLLM)  # seed env: LLM_PROVIDER=fake
    gemini = llm.get_llm("gemini")
    assert isinstance(gemini, llm.GeminiLLM) and gemini.model == llm.DEFAULT_MODELS["gemini"]
    assert llm.get_llm("gemini", "gemini-4-hydrogen").model == "gemini-4-hydrogen"
    assert isinstance(llm.get_llm("anthropic"), llm.AnthropicLLM)
    with pytest.raises(ValueError):
        llm.get_llm("openai")
    assert llm.gemini_thinking_config("gemini-4-hydrogen") == {"thinking_level": "low"}
    assert llm.gemini_thinking_config("gemini-3.8-flash") == {"thinking_level": "low"}
    assert llm.gemini_thinking_config("gemini-3.6-flash") == {"thinking_level": "minimal"}
    assert llm.gemini_thinking_config("gemini-3.5-flash-lite") == {"thinking_level": "minimal"}
    assert llm.gemini_thinking_config("gemini-2.5-flash-lite") == {"thinking_budget": 0}
    closed = llm._closed_schema(
        {
            "type": "object",
            "properties": {"a": {"type": "array", "items": {"type": "object", "properties": {}}}},
        }
    )
    assert (
        closed["additionalProperties"] is False
        and closed["properties"]["a"]["items"]["additionalProperties"] is False
    )


async def test_missing_key_is_unavailable_not_a_crash(seed_env):  # noqa: F811
    for provider in (llm.GeminiLLM(api_key=""), llm.AnthropicLLM(api_key="")):
        assert provider.available is False
        with pytest.raises(llm.LLMUnavailable):
            await provider.complete("hello")
        with pytest.raises(llm.LLMUnavailable):
            [p async for p in provider.stream("hello")]


# ---- live (skipped without a key) -----------------------------------------------------------------
def _repo_gemini_key() -> str:
    from niyam.config import Settings

    return os.environ.get("GEMINI_API_KEY") or Settings().gemini_api_key


@pytest.mark.llm
@pytest.mark.db
async def test_live_gemini_grounded_answer(seeded, monkeypatch):  # noqa: F811
    """One streamed call and nothing else: the free tier is shared with the eval harness."""
    key = _repo_gemini_key()
    if not key:
        pytest.skip("GEMINI_API_KEY is not set")
    monkeypatch.setenv("LLM_RPM", "10")
    get_settings.cache_clear()
    live = llm.GeminiLLM(api_key=key)
    kinds, final = [], None
    async for kind, payload in answer_events(KYC_Q, llm=live):
        kinds.append(kind)
        final = payload
    get_settings.cache_clear()
    assert kinds[-1] == "final" and final.abstain_reason != "llm_unavailable", final.abstain_reason
    assert not final.abstained and "token" in kinds
    assert "two years" in final.answer_markdown and final.citations
    assert final.citations[0].document_id == "seed-md-kyc" and final.usage["output_tokens"] > 0
