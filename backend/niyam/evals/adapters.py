"""The only place the eval harness touches the retrieval / generation packages.

Contract used (``backend/niyam/retrieval/README.md``):

* ``niyam.retrieval.pipeline.retrieve(question, config=, top_k=, filters=, dedupe=, max_per_document=)``
  -> ``RetrievalResult(results: list[Hit], timings_ms, top_score, top_rerank_score, ...)``; for ranking
  metrics we call it with ``top_k=10, dedupe=False, max_per_document=0`` (raw ranking of the final stage).
* ``niyam.generation.answer.answer(question, config=, llm=, abstain_threshold=)`` -> ``Answer``; we pass
  ``abstain_threshold=-inf`` so the LLM always runs and the score gate is applied post hoc by the
  harness (that is what makes threshold calibration possible without a second generation pass).
* ``niyam.generation.llm.get_llm(model=, cache=True)`` -> shared, rate-limited LLM.

``FakeBackend`` implements the same surface over a ``MemoryCorpus`` for tests and the offline demo.
"""

from __future__ import annotations

import hashlib
import math
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from niyam.evals.corpus import CorpusChunk, MemoryCorpus
from niyam.evals.text import tokens

EVAL_TOP_K = 10

# Retrieval-only variants: "<config>@<key>=<int>[,<key>=<int>]", e.g. "hybrid_rerank@top_n=20".
# Each key maps to a Settings attribute that the pipeline reads per call; it is overridden only for the
# duration of that variant's retrieve() calls and recorded in the run's settings.variants.
VARIANT_KEYS = {"top_n": "rerank_top_n", "arm_k": "arm_top_k", "rrf_k": "rrf_k"}


def parse_variant(name: str) -> tuple[str, dict[str, int]]:
    """'hybrid_rerank@top_n=20' -> ('hybrid_rerank', {'rerank_top_n': 20}); a plain config -> (name, {})."""
    if "@" not in name:
        return name, {}
    base, _, spec = name.partition("@")
    out: dict[str, int] = {}
    for part in spec.split(","):
        key, eq, val = part.partition("=")
        if not eq or key.strip() not in VARIANT_KEYS:
            raise ValueError(f"bad variant {name!r}: use <config>@<key>=<int>, keys {sorted(VARIANT_KEYS)}")
        out[VARIANT_KEYS[key.strip()]] = int(val)
    return base, out


@contextmanager
def settings_override(overrides: dict[str, int]) -> Iterator[None]:
    if not overrides:
        yield
        return
    from niyam.config import get_settings

    s = get_settings()
    old = {k: getattr(s, k) for k in overrides}
    try:
        for k, v in overrides.items():
            setattr(s, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(s, k, v)


def current_retrieval_settings() -> dict[str, Any]:
    from niyam.config import get_settings

    s = get_settings()
    keys = (
        "rerank_top_n",
        "arm_top_k",
        "rrf_k",
        "context_top_k",
        "max_chunks_per_document",
        "context_twin_cap",  # being added by the API owner (CONTEXT_TWIN_CAP, 0 disables); None = absent
        "lexical_backend",
        "reranker_model",
        "embedding_model",
    )
    return {k: getattr(s, k, None) for k in keys}


@dataclass(slots=True)
class RetrievedHit:
    chunk_id: int
    document_id: str
    text: str
    score: float
    rank: int


@dataclass(slots=True)
class RetrievalRun:
    hits: list[RetrievedHit]
    timings_ms: dict[str, float]
    top_score: float | None = None
    top_rerank_score: float | None = None


@dataclass(slots=True)
class AnswerRun:
    abstained: bool
    abstain_reason: str | None
    answer_markdown: str
    citations: list[dict[str, Any]]  # {marker, chunk_id, quote}
    context: list[RetrievedHit]
    top_score: float | None
    timings_ms: dict[str, float] = field(default_factory=dict)
    model: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    raw_answer: str | None = None  # model output before citation verification (diagnosis)


class Backend(Protocol):
    name: str

    async def retrieve(self, question: str, config: str, top_k: int = EVAL_TOP_K) -> RetrievalRun: ...
    async def answer(self, question: str, config: str) -> AnswerRun: ...
    def models(self) -> dict[str, str | None]: ...
    def retrieval_settings(self) -> dict[str, Any]: ...
    def judge_provider(self, model: str) -> Any | None: ...
    async def close(self) -> None: ...


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _hit(h: Any) -> RetrievedHit:
    return RetrievedHit(
        chunk_id=int(_get(h, "chunk_id")),
        document_id=str(_get(h, "document_id")),
        text=str(_get(h, "text") or ""),
        score=float(_get(h, "score") or 0.0),
        rank=int(_get(h, "rank") or 0),
    )


class PipelineBackend:
    """Real retrieval + generation. Imports lazily so retrieval-only runs never import generation."""

    name = "pipeline"

    def __init__(self, *, cache_only: bool = False) -> None:
        from niyam.retrieval import pipeline

        self._pipeline = pipeline
        self._llm: Any = None
        self.cache_only = cache_only

    async def retrieve(self, question: str, config: str, top_k: int = EVAL_TOP_K) -> RetrievalRun:
        base, overrides = parse_variant(config)
        t0 = time.perf_counter()
        with settings_override(overrides):
            r = await self._pipeline.retrieve(
                question, config=base, top_k=top_k, dedupe=False, max_per_document=0
            )
        timings = dict(_get(r, "timings_ms") or {})
        timings.setdefault("total", (time.perf_counter() - t0) * 1000)
        return RetrievalRun(
            hits=[_hit(h) for h in _get(r, "results") or []],
            timings_ms=timings,
            top_score=_get(r, "top_score"),
            top_rerank_score=_get(r, "top_rerank_score"),
        )

    def _shared_llm(self) -> Any:
        if self._llm is None:
            from niyam.generation.llm import get_llm

            self._llm = get_llm(cache=True)
            if getattr(self, "cache_only", False):
                _make_cache_only(self._llm)
        return self._llm

    async def answer(self, question: str, config: str) -> AnswerRun:
        from niyam.generation.answer import answer

        a = await answer(question, config=config, llm=self._shared_llm(), abstain_threshold=float("-inf"))
        return AnswerRun(
            abstained=bool(_get(a, "abstained")),
            abstain_reason=_get(a, "abstain_reason"),
            answer_markdown=_get(a, "answer_markdown") or "",
            citations=[
                {
                    "marker": _get(c, "marker"),
                    "chunk_id": int(_get(c, "chunk_id")),
                    "quote": _get(c, "quote") or "",
                }
                for c in _get(a, "citations") or []
            ],
            context=[_hit(h) for h in _get(a, "context") or []],
            top_score=_get(a, "top_score"),
            timings_ms=dict(_get(a, "timings_ms") or {}),
            model=_get(a, "model") or "",
            usage=dict(_get(a, "usage") or {}),
            raw_answer=_get(a, "raw_answer"),
        )

    def models(self) -> dict[str, str | None]:
        from niyam.config import get_settings

        s = get_settings()
        llm: str | None = s.llm_model or None
        try:
            from niyam.generation.llm import default_model

            llm = default_model()
        except Exception:  # generation package absent or misconfigured: report what settings say
            pass
        return {"embedding": s.embedding_model, "reranker": s.reranker_model, "llm": llm}

    def retrieval_settings(self) -> dict[str, Any]:
        return current_retrieval_settings()

    def judge_provider(self, model: str) -> Any | None:
        """The judge rides on the shared generation LLM (one process-wide rate limiter) when it exists."""
        try:
            from niyam.generation.llm import get_llm
        except ImportError:
            return None
        return SharedLLMProvider(get_llm(model=model, cache=False), model)

    async def close(self) -> None:
        close = getattr(self._pipeline, "close_retrieval", None)
        if close is not None:
            await close()


def _make_cache_only(llm: Any) -> None:
    """Cache hits still return from ``llm.complete``; any call that would reach the provider raises
    ``LLMUnavailable`` instead (so ``answer()`` reports llm_unavailable and the runner stops: zero live calls)."""
    from niyam.generation.llm import LLMUnavailable

    async def _refuse(*args: Any, **kwargs: Any) -> Any:
        raise LLMUnavailable("cache-only run: generation not in cache")

    def _refuse_stream(*args: Any, **kwargs: Any) -> Any:
        raise LLMUnavailable("cache-only run: generation not in cache")

    llm._complete_once = _refuse
    llm._stream_once = _refuse_stream


class SharedLLMProvider:
    """Adapts ``niyam.generation.llm.LLM`` to ``evals.llm.Provider``. The judge keeps its own cache."""

    def __init__(self, llm: Any, model: str):
        self._llm = llm
        self.model = model

    async def generate_json(self, system, prompt, schema, temperature):
        from niyam.evals.llm import QuotaExhausted

        try:
            from niyam.generation.llm import LLMUnavailable
        except ImportError:  # pragma: no cover
            LLMUnavailable = RuntimeError  # noqa: N806
        try:
            resp = await self._llm.complete(
                prompt, system=system, json_schema=schema, temperature=temperature
            )
        except LLMUnavailable as e:
            # retries were already spent inside the shared client: stop, keep the cache, resume later
            raise QuotaExhausted(str(e)[:300]) from e
        return resp.text, {"input_tokens": resp.input_tokens or 0, "output_tokens": resp.output_tokens or 0}


# ---------------------------------------------------------------- fake backend (tests, offline demo)


def _h(*parts: str) -> float:
    d = hashlib.sha256("\x1f".join(parts).encode()).digest()
    return int.from_bytes(d[:8], "big") / 2**64


class FakeBackend:
    """Deterministic retrieval over a MemoryCorpus with deliberately different quality per config:
    ``bm25`` = idf-weighted token overlap, ``dense`` = overlap blurred by seeded noise, ``hybrid`` = RRF of the
    two, ``hybrid_rerank`` = hybrid top 30 re-scored by question-token coverage. Numbers it produces are
    SAMPLE DATA and must never be presented as measurements of Niyam."""

    name = "fake"

    def __init__(self, corpus: MemoryCorpus, *, noise: float = 0.6, latency_ms: float = 1.0):
        self.corpus = corpus
        self.chunks: list[CorpusChunk] = corpus.all_chunks()
        self._tok = {c.id: Counter(tokens(c.text)) for c in self.chunks}
        df: Counter[str] = Counter()
        for t in self._tok.values():
            df.update(t.keys())
        n = max(1, len(self.chunks))
        self._idf = {w: math.log(1 + n / f) for w, f in df.items()}
        self.noise = noise
        self.latency_ms = latency_ms

    def _lex(self, q: str) -> list[tuple[float, CorpusChunk]]:
        qt = set(tokens(q))
        return sorted(
            ((sum(self._idf.get(w, 0) for w in qt if w in self._tok[c.id]), c) for c in self.chunks),
            key=lambda x: (-x[0], x[1].id),
        )

    def _dense(self, q: str) -> list[tuple[float, CorpusChunk]]:
        lex = {c.id: s for s, c in self._lex(q)}
        top = max(lex.values() or [1.0]) or 1.0
        scored = [(lex[c.id] / top + self.noise * _h(q, str(c.id), "dense"), c) for c in self.chunks]
        return sorted(scored, key=lambda x: (-x[0], x[1].id))

    def _hybrid(self, q: str) -> list[tuple[float, CorpusChunk]]:
        rrf: dict[int, float] = {}
        by_id = {c.id: c for c in self.chunks}
        for lst in (self._lex(q)[:50], self._dense(q)[:50]):
            for r, (_, c) in enumerate(lst, start=1):
                rrf[c.id] = rrf.get(c.id, 0.0) + 1.0 / (60 + r)
        return sorted(((s, by_id[i]) for i, s in rrf.items()), key=lambda x: (-x[0], x[1].id))

    def _rerank(self, q: str, top_n: int = 30) -> list[tuple[float, CorpusChunk]]:
        qt = set(tokens(q))
        cands = self._hybrid(q)[:top_n]
        scored = [
            (8 * len(qt & set(self._tok[c.id])) / max(1, len(qt)) - 4 + 0.5 * _h(q, str(c.id), "rr"), c)
            for _, c in cands
        ]
        return sorted(scored, key=lambda x: (-x[0], x[1].id))

    def _rank(self, q: str, config: str) -> list[tuple[float, CorpusChunk]]:
        config, overrides = parse_variant(config)
        if config == "hybrid_rerank":
            return self._rerank(q, overrides.get("rerank_top_n", 30))
        fn = {"bm25": self._lex, "dense": self._dense, "hybrid": self._hybrid, "hybrid_rerank": self._rerank}[
            config
        ]
        return fn(q)

    async def retrieve(self, question: str, config: str, top_k: int = EVAL_TOP_K) -> RetrievalRun:
        ranked = self._rank(question, config)
        hits = [
            RetrievedHit(c.id, c.document_id, c.text, round(s, 6), i)
            for i, (s, c) in enumerate(ranked[:top_k], 1)
        ]
        reranked = parse_variant(config)[0] == "hybrid_rerank"
        lat = self.latency_ms * (1 + 3 * _h(question, config, "lat")) * (4 if reranked else 1)
        top = hits[0].score if hits else None
        return RetrievalRun(hits, {"total": round(lat, 3)}, top, top if reranked else None)

    async def answer(self, question: str, config: str) -> AnswerRun:
        r = await self.retrieve(question, config, top_k=8)
        qt = set(tokens(question))
        best = r.hits[0] if r.hits else None
        overlap = len(qt & set(tokens(best.text))) / max(1, len(qt)) if best else 0.0
        if best is None or overlap < 0.3:
            return AnswerRun(
                True,
                "not_answerable",
                "Not found in the indexed RBI documents.",
                [],
                r.hits,
                r.top_rerank_score,
                model="fake-llm",
            )
        sentence = best.text.split(". ")[0].rstrip(".") + "."
        quote = " ".join(best.text.split()[:8])
        return AnswerRun(
            False,
            None,
            f"{sentence} [1]",
            [{"marker": 1, "chunk_id": best.chunk_id, "quote": quote}],
            r.hits,
            r.top_rerank_score,
            model="fake-llm",
        )

    def models(self) -> dict[str, str | None]:
        return {"embedding": "fake", "reranker": "fake", "llm": "fake-llm"}

    def retrieval_settings(self) -> dict[str, Any]:
        return {"backend": "fake", "rerank_top_n": 30}

    def judge_provider(self, model: str) -> Any | None:
        return None

    async def close(self) -> None:
        return None


def fake_judge_fn(system: str | None, prompt: str, schema: dict | None) -> dict[str, Any]:
    """Schema-shaped canned judge output for the fake demo / tests (not a real judgement)."""
    props = (schema or {}).get("properties", {})
    if "key_points" in props:
        return {
            "key_points": [{"point": "main point", "status": "present"}],
            "verdict": "correct",
            "rationale": "fake judge",
        }
    if "statements" in props:
        item = props["statements"].get("items", {})
        if item.get("type") == "string":
            return {"statements": ["statement one", "statement two"]}
        return {
            "statements": [
                {"statement": "statement one", "reason": "fake", "verdict": 1},
                {"statement": "statement two", "reason": "fake", "verdict": 0},
            ]
        }
    return {}
