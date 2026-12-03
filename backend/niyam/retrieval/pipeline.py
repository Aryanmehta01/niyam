"""The retrieval pipeline: four switchable configs with per-stage results and timings.

    dense          query embedding -> pgvector HNSW
    bm25           lexical index (bm25s, or Postgres FTS when LEXICAL_BACKEND=pg_fts)
    hybrid         both arms (top `arm_top_k` each) -> reciprocal rank fusion
    hybrid_rerank  hybrid -> cross-encoder over the fused top `rerank_top_n`

See README.md in this package for the stable interface.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import structlog

from niyam.config import RETRIEVAL_CONFIGS, get_settings
from niyam.db import close_pool, get_pool, open_pool
from niyam.types import Hit

from .dedupe import select_context, twin_cap_setting
from .embedder import get_embedder
from .filters import Filters
from .fusion import rrf
from .lexical import get_lexical_index
from .rerank import get_reranker
from .store import ChunkRow, dense_search, fetch_chunks

log = structlog.get_logger(__name__)

__all__ = [
    "Filters",
    "RetrievalResult",
    "RetrievedHit",
    "StageEvent",
    "close_retrieval",
    "hit_lite_to_dict",
    "hit_to_dict",
    "init_retrieval",
    "iter_retrieve",
    "retrieve",
]

STAGES = ("bm25", "dense", "fused", "reranked")


@dataclass(slots=True)
class RetrievedHit(Hit):
    """A `niyam.types.Hit` that also carries the regulated-entity type its document applies to
    (`documents.meta->>'entity'`, None when the document is not entity-specific)."""

    entity: str | None = None
    superseded_by: str | None = None  # set only when include_superseded let an old version in


def hit_to_dict(hit: Hit) -> dict[str, Any]:
    """The SPEC Hit shape plus `entity` and `superseded_by` (null when the document has none)."""
    return {
        "chunk_id": hit.chunk_id,
        "document_id": hit.document_id,
        "title": hit.title,
        "source_type": hit.source_type,
        "department": hit.department,
        "entity": getattr(hit, "entity", None),
        "superseded_by": getattr(hit, "superseded_by", None),
        "issued_on": hit.issued_on.isoformat() if hit.issued_on else None,
        "url": hit.url,
        "heading_path": list(hit.heading_path),
        "text": hit.text,
        "score": hit.score,
        "rank": hit.rank,
        "ranks": dict(hit.ranks),
    }


def hit_lite_to_dict(hit: Hit) -> dict[str, Any]:
    return {
        "chunk_id": hit.chunk_id,
        "document_id": hit.document_id,
        "title": hit.title,
        "heading_path": list(hit.heading_path),
        "score": hit.score,
        "rank": hit.rank,
    }


@dataclass(slots=True)
class StageEvent:
    """One finished stage, emitted while the pipeline runs (drives the SSE `stage` events)."""

    name: str  # bm25 | dense | fused | reranked
    hits: list[Hit]
    ms: float


@dataclass(slots=True)
class RetrievalResult:
    question: str
    config: str
    results: list[Hit]
    stages: dict[str, list[Hit]]
    timings_ms: dict[str, float]
    top_score: float | None
    top_rerank_score: float | None
    filters: Filters = field(default_factory=Filters)

    def to_dict(self, stage_limit: int | None = None) -> dict[str, Any]:
        return {
            "question": self.question,
            "config": self.config,
            "filters": self.filters.to_dict(),
            "stages": {
                name: [hit_to_dict(h) for h in (hits if stage_limit is None else hits[:stage_limit])]
                for name, hits in self.stages.items()
            },
            "results": [hit_to_dict(h) for h in self.results],
            "timings_ms": dict(self.timings_ms),
            "top_score": self.top_score,
            "top_rerank_score": self.top_rerank_score,
        }


# ---- lifecycle ------------------------------------------------------------------------------
_owns_pool = False


async def init_retrieval(*, warm: bool = True) -> None:
    """Open the DB pool if needed, load the models once, load or rebuild the lexical index. Idempotent."""
    global _owns_pool
    try:
        get_pool()
    except RuntimeError:
        await open_pool()
        _owns_pool = True
    embedder = await asyncio.to_thread(get_embedder)
    reranker = await asyncio.to_thread(get_reranker)
    await get_lexical_index().ensure_ready()
    if warm:
        await asyncio.to_thread(embedder.embed_query, "warm up")
        await asyncio.to_thread(reranker.score, "warm up", ["warm up passage"])


async def close_retrieval() -> None:
    """Close the DB pool if init_retrieval opened it (models stay loaded for the life of the process)."""
    global _owns_pool
    if _owns_pool:
        await close_pool()
        _owns_pool = False


INDEX_CHECK_INTERVAL_S = 30.0
_index_checked_at = 0.0
_index_lock = asyncio.Lock()


async def _ensure_ready() -> None:
    """Make sure the pool and the lexical index are there, and re-check every 30 s that the index
    still matches the tables (ingest can change documents under a running server)."""
    global _index_checked_at
    try:
        get_pool()
    except RuntimeError:
        await init_retrieval(warm=False)
        _index_checked_at = time.monotonic()
        return
    index = get_lexical_index()
    due = time.monotonic() - _index_checked_at > INDEX_CHECK_INTERVAL_S
    if getattr(index, "_loaded", True) is False or due:
        async with _index_lock:
            await index.ensure_ready()
            _index_checked_at = time.monotonic()


# ---- pipeline -------------------------------------------------------------------------------
def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 2)


def _make_hits(
    stage: str,
    scored: list[tuple[int, float]],
    rows: Mapping[int, ChunkRow],
    ranks: dict[int, dict[str, int]],
) -> list[Hit]:
    hits: list[Hit] = []
    for chunk_id, score in scored:
        row = rows.get(chunk_id)
        if row is None:  # chunk deleted between index build and query
            continue
        rank = len(hits) + 1
        chunk_ranks = ranks.setdefault(chunk_id, {})
        chunk_ranks[stage] = rank
        hits.append(
            RetrievedHit(
                chunk_id=chunk_id,
                document_id=row.document_id,
                title=row.title,
                source_type=row.source_type,
                department=row.department,
                issued_on=row.issued_on,
                url=row.url,
                heading_path=row.heading_path,
                text=row.text,
                score=float(score),
                rank=rank,
                ranks=chunk_ranks,  # shared per chunk, so every stage's Hit sees the complete picture
                entity=row.entity,
                superseded_by=row.superseded_by,
            )
        )
    return hits


async def iter_retrieve(
    question: str,
    config: str | None = None,
    top_k: int | None = None,
    filters: Filters | Mapping[str, Any] | None = None,
    *,
    dedupe: bool = True,
    max_per_document: int | None = None,
    twin_cap: int | None = None,
    include_superseded: bool | None = None,
    rerank_top_n: int | None = None,
) -> AsyncIterator[StageEvent | RetrievalResult]:
    """Run the pipeline, yielding a StageEvent as each stage finishes and the RetrievalResult last."""
    settings = get_settings()
    config = config or settings.default_config
    if config not in RETRIEVAL_CONFIGS:
        raise ValueError(
            f"unknown retrieval config {config!r}; expected one of {', '.join(RETRIEVAL_CONFIGS)}"
        )
    question = (question or "").strip()
    if not question:
        raise ValueError("question is empty")
    top_k = settings.context_top_k if top_k is None else int(top_k)
    if top_k < 1:
        raise ValueError("top_k must be >= 1")
    cap = settings.max_chunks_per_document if max_per_document is None else int(max_per_document)
    # The twin cap is part of de-duplication: dedupe=False returns the ranker's order untouched.
    twins = (twin_cap_setting() if twin_cap is None else int(twin_cap)) if dedupe else 0
    flt = Filters.coerce(filters)
    if include_superseded is not None:
        flt = replace(flt, include_superseded=bool(include_superseded))
    await _ensure_ready()

    started = time.perf_counter()
    timings: dict[str, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    stages: dict[str, list[Hit]] = {}
    use_bm25 = config != "dense"
    use_dense = config != "bm25"
    # A single-arm config must be able to fill top_k on its own; the hybrid arms stay at arm_top_k.
    arm_k = settings.arm_top_k if (use_bm25 and use_dense) else max(settings.arm_top_k, top_k * 3)

    async def bm25_arm() -> list[tuple[int, float]]:
        t = time.perf_counter()
        out = await get_lexical_index().search(question, arm_k, flt)
        timings["bm25"] = _ms(t)
        return out

    async def dense_arm() -> list[tuple[int, float]]:
        t = time.perf_counter()
        vector = await asyncio.to_thread(get_embedder().embed_query, question)
        timings["embed"] = _ms(t)
        out = await dense_search(vector, arm_k, flt)
        timings["dense"] = _ms(t)  # the whole dense arm: embedding + ANN search
        return out

    bm25_scored: list[tuple[int, float]] = []
    dense_scored: list[tuple[int, float]] = []
    if use_bm25 and use_dense:
        bm25_scored, dense_scored = await asyncio.gather(bm25_arm(), dense_arm())
    elif use_bm25:
        bm25_scored = await bm25_arm()
    else:
        dense_scored = await dense_arm()

    t = time.perf_counter()
    rows = await fetch_chunks(sorted({cid for cid, _ in bm25_scored} | {cid for cid, _ in dense_scored}))
    timings["hydrate"] = _ms(t)

    final: list[Hit] = []
    if use_bm25:
        final = stages["bm25"] = _make_hits("bm25", bm25_scored, rows, ranks)
        yield StageEvent("bm25", final, timings["bm25"])
    if use_dense:
        final = stages["dense"] = _make_hits("dense", dense_scored, rows, ranks)
        yield StageEvent("dense", final, timings["dense"])

    if use_bm25 and use_dense:
        t = time.perf_counter()
        fused = rrf(
            {"bm25": [h.chunk_id for h in stages["bm25"]], "dense": [h.chunk_id for h in stages["dense"]]},
            k=settings.rrf_k,
        )
        final = stages["fused"] = _make_hits("fused", fused, rows, ranks)
        timings["fuse"] = _ms(t)
        yield StageEvent("fused", final, timings["fuse"])

    top_rerank_score: float | None = None
    if config == "hybrid_rerank":
        t = time.perf_counter()
        n_rerank = settings.rerank_top_n if rerank_top_n is None else int(rerank_top_n)
        if n_rerank < 1:
            raise ValueError("rerank_top_n must be >= 1")
        candidates = stages["fused"][:n_rerank]
        scores = await asyncio.to_thread(
            get_reranker().score, question, [rows[h.chunk_id].embed_text for h in candidates]
        )
        order = sorted(zip(candidates, scores, strict=True), key=lambda pair: (-pair[1], pair[0].rank))
        final = stages["reranked"] = _make_hits("reranked", [(h.chunk_id, s) for h, s in order], rows, ranks)
        timings["rerank"] = _ms(t)
        top_rerank_score = final[0].score if final else None
        yield StageEvent("reranked", final, timings["rerank"])

    results = select_context(final, top_k, dedupe=dedupe, max_per_document=cap, twin_cap=twins)
    timings["total"] = _ms(started)
    yield RetrievalResult(
        question=question,
        config=config,
        results=results,
        stages=stages,
        timings_ms=timings,
        top_score=final[0].score if final else None,
        top_rerank_score=top_rerank_score,
        filters=flt,
    )


async def retrieve(
    question: str,
    config: str | None = None,
    top_k: int | None = None,
    filters: Filters | Mapping[str, Any] | None = None,
    *,
    dedupe: bool = True,
    max_per_document: int | None = None,
    twin_cap: int | None = None,
    include_superseded: bool | None = None,
    rerank_top_n: int | None = None,
) -> RetrievalResult:
    """Retrieve chunks for a question with one of the four configs. See README.md for the contract."""
    result: RetrievalResult | None = None
    async for item in iter_retrieve(
        question,
        config,
        top_k,
        filters,
        dedupe=dedupe,
        max_per_document=max_per_document,
        twin_cap=twin_cap,
        include_superseded=include_superseded,
        rerank_top_n=rerank_top_n,
    ):
        if isinstance(item, RetrievalResult):
            result = item
    assert result is not None
    return result
