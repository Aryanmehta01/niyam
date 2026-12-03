"""All /api routes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

import orjson
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg.types.json import Jsonb
from sse_starlette import EventSourceResponse, ServerSentEvent

from niyam.config import get_settings
from niyam.evals import store as eval_store
from niyam.generation import abstain
from niyam.generation.answer import Answer, answer_events
from niyam.generation.llm import default_model
from niyam.retrieval.dbx import connection, fetch_one
from niyam.retrieval.lexical import get_lexical_index
from niyam.retrieval.pipeline import hit_lite_to_dict, hit_to_dict, retrieve

from . import schemas
from .ratelimit import rate_limit

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/api")

SEARCH_TIMEOUT_S = 30.0
_DOC_COLUMNS = "id, source_type, rbi_id, title, department, reference_no, issued_on, url, pdf_url, n_chunks, fetched_at, meta"
_DOC_COLUMNS_D = ", ".join(f"d.{c}" for c in _DOC_COLUMNS.split(", "))
_DOC_SELECT = (
    _DOC_COLUMNS + ", nullif(btrim(meta->>'entity'), '') AS entity, "
    "nullif(meta->>'superseded_by', '') AS superseded_by, "
    "meta->>'superseded_source' AS superseded_source, meta->>'superseded_evidence' AS superseded_evidence"
)
_counts_cache: dict[str, Any] = {"at": 0.0, "value": None}
COUNTS_TTL_S = 30.0


def reset_caches() -> None:
    """Called at startup: a new process (or a new app in tests) must not serve another corpus's numbers."""
    _counts_cache.update(at=0.0, value=None)
    _stats_cache.update(at=0.0, value=None)
    _entities_cache.update(at=0.0, value=None)


# ---- health and corpus --------------------------------------------------------------------------
async def _counts() -> tuple[int, int]:
    """Cached for 30 s so /api/health stays cheap."""
    now = time.monotonic()
    if _counts_cache["value"] is None or now - _counts_cache["at"] > COUNTS_TTL_S:
        async with connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            row = await fetch_one(
                conn, "SELECT (SELECT count(*) FROM documents) AS d, (SELECT count(*) FROM chunks) AS c"
            )
        _counts_cache.update(at=now, value=(int(row["d"]), int(row["c"])))
    return _counts_cache["value"]


@router.get("/health", response_model=schemas.Health, tags=["meta"])
async def health(request: Request) -> dict[str, Any]:
    settings = get_settings()
    status = "ok"
    try:
        documents, chunks = await _counts()
    except Exception as exc:  # noqa: BLE001 - health must answer even when the database does not
        log.warning("health_db_error", error=str(exc))
        documents, chunks, status = 0, 0, "degraded"
    llm = getattr(request.app.state, "llm", None)
    llm_available = bool(llm is not None and llm.available)
    threshold, source = abstain.resolve_threshold()
    index = get_lexical_index()
    return {
        "status": status,
        "version": request.app.version,
        "documents": documents,
        "chunks": chunks,
        "models": {
            "embedding": settings.embedding_model,
            "reranker": settings.reranker_model,
            "llm": getattr(llm, "model", None) or default_model(),
        },
        "index_built_at": index.built_at,
        "lexical_backend": index.name,
        "llm_provider": settings.llm_provider,
        "llm_available": llm_available,
        "abstain_threshold": {"value": threshold, "source": source},
    }


TOKEN_BUCKETS = (
    0,
    50,
    80,
    100,
    150,
    200,
    250,
    300,
    350,
    400,
    450,
    500,
    520,
    10_000,
)  # as in the ingest stats
STATS_TTL_S = 300.0
_stats_cache: dict[str, Any] = {"at": 0.0, "value": None}


async def _stats_from_db() -> dict[str, Any]:
    """The core of corpus_stats.json, computed live, with the same keys the ingest pipeline writes."""
    async with connection() as conn, conn.transaction():
        await conn.execute("SET LOCAL statement_timeout = '20s'")

        async def q(sql: str) -> list[dict[str, Any]]:
            return await (await conn.execute(sql)).fetchall()  # type: ignore[arg-type]

        totals = (
            await q(
                "SELECT (SELECT count(*) FROM documents) AS documents, count(*) AS chunks, "
                "coalesce(sum(token_count), 0) AS tokens, count(*) FILTER (WHERE embedding IS NULL) AS null_embeddings, "
                "min(token_count) AS tmin, max(token_count) AS tmax, avg(token_count) AS tmean, "
                "percentile_cont(ARRAY[0.05, 0.25, 0.5, 0.75, 0.95]) WITHIN GROUP (ORDER BY token_count) AS pct FROM chunks"
            )
        )[0]
        by_type = await q("SELECT source_type AS k, count(*) AS n FROM documents GROUP BY 1 ORDER BY 1")
        chunks_by_type = await q(
            "SELECT d.source_type AS k, count(*) AS n FROM chunks c JOIN documents d ON d.id = c.document_id GROUP BY 1 ORDER BY 1"
        )
        by_year = await q(
            "SELECT extract(year FROM issued_on)::int AS k, count(*) AS n FROM documents GROUP BY 1 ORDER BY 1"
        )
        by_dept = await q(
            "SELECT coalesce(department, 'unknown') AS k, count(*) AS n FROM documents GROUP BY 1 ORDER BY 2 DESC, 1"
        )
        bounds = ", ".join(str(b) for b in TOKEN_BUCKETS[1:-1])
        buckets = await q(
            f"SELECT width_bucket(token_count, ARRAY[{bounds}]) AS b, count(*) AS n FROM chunks GROUP BY 1"
        )
        dates = (
            await q(
                "SELECT min(issued_on) AS lo, max(issued_on) AS hi, max(fetched_at) AS fetched FROM documents"
            )
        )[0]
    counts = {int(r["b"]): int(r["n"]) for r in buckets}
    pct = totals["pct"] or [None] * 5
    return {
        "documents": int(totals["documents"]),
        "chunks": int(totals["chunks"]),
        "tokens": int(totals["tokens"]),
        "documents_by_type": {r["k"]: int(r["n"]) for r in by_type},
        "chunks_by_type": {r["k"]: int(r["n"]) for r in chunks_by_type},
        "documents_by_year": {str(r["k"]) if r["k"] is not None else "unknown": int(r["n"]) for r in by_year},
        "documents_by_department": {r["k"]: int(r["n"]) for r in by_dept},
        "chunk_tokens": {
            "p05": pct[0],
            "p25": pct[1],
            "median": pct[2],
            "p75": pct[3],
            "p95": pct[4],
            "min": totals["tmin"],
            "max": totals["tmax"],
            "mean": round(float(totals["tmean"] or 0), 1),
        },
        "token_histogram": [
            {"min": lo, "max": hi, "count": counts.get(i, 0)}
            for i, (lo, hi) in enumerate(zip(TOKEN_BUCKETS, TOKEN_BUCKETS[1:], strict=False))
        ],
        "null_embeddings": int(totals["null_embeddings"]),
        "issued_range": {"min": dates["lo"], "max": dates["hi"]},
        "last_fetched_at": dates["fetched"],
        "models": {"embedding": get_settings().embedding_model},
        "computed_from": "database",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


@router.get("/corpus/stats", tags=["corpus"])
async def corpus_stats() -> Any:
    """What is indexed. Always computed from the database (cached for five minutes), so it works on a
    host that has no ingest artefacts. When ingest's richer `corpus_stats.json` is present and
    describes the same corpus (same document and chunk counts), its extra fields are included."""
    now = time.monotonic()
    if _stats_cache["value"] is not None and now - _stats_cache["at"] <= STATS_TTL_S:
        return _stats_cache["value"]
    stats = await _stats_from_db()
    try:
        from_file = orjson.loads(
            await asyncio.to_thread((get_settings().processed_dir / "corpus_stats.json").read_bytes)
        )
        if isinstance(from_file, dict) and (from_file.get("documents"), from_file.get("chunks")) == (
            stats["documents"],
            stats["chunks"],
        ):
            stats = {**stats, **from_file, "computed_from": "corpus_stats.json"}
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log.warning("corpus_stats_file_unreadable", error=str(exc))
    _stats_cache.update(at=now, value=stats)
    return stats


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.get("/documents", response_model=schemas.DocumentList, tags=["corpus"])
async def list_documents(
    query: Annotated[
        str | None, Query(max_length=200, description="matches title, reference number or RBI id")
    ] = None,
    source_type: schemas.SourceType | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    where, params = ["TRUE"], []
    if query and query.strip():
        where.append("(title ILIKE %s OR reference_no ILIKE %s OR rbi_id ILIKE %s OR id ILIKE %s)")
        params += [_like(query.strip())] * 4
    if source_type:
        where.append("source_type = %s")
        params.append(source_type)
    clause = " AND ".join(where)
    async with connection() as conn:
        total = await fetch_one(conn, f"SELECT count(*) AS n FROM documents WHERE {clause}", params)
        rows = await (
            await conn.execute(
                f"SELECT {_DOC_SELECT} FROM documents WHERE {clause} "
                "ORDER BY issued_on DESC NULLS LAST, id LIMIT %s OFFSET %s",
                [*params, limit, offset],
            )
        ).fetchall()
    return {"total": int(total["n"]), "items": rows}


@router.get("/documents/{document_id}", response_model=schemas.DocumentDetail, tags=["corpus"])
async def get_document(document_id: str) -> dict[str, Any]:
    async with connection() as conn:
        doc = await (
            await conn.execute(f"SELECT {_DOC_SELECT} FROM documents WHERE id = %s", [document_id])
        ).fetchone()
        if doc is None:
            raise HTTPException(404, "Document not found.")
        chunks = await (
            await conn.execute(
                "SELECT id, ordinal, heading_path, text FROM chunks WHERE document_id = %s ORDER BY ordinal",
                [document_id],
            )
        ).fetchall()
    return {**doc, "chunks": chunks}


@router.get("/chunks/{chunk_id}", response_model=schemas.ChunkDetail, tags=["corpus"])
async def get_chunk(chunk_id: int) -> dict[str, Any]:
    if not 0 < chunk_id < 2**63:
        raise HTTPException(404, "Chunk not found.")
    async with connection() as conn:
        chunk = await (
            await conn.execute(
                "SELECT id, document_id, ordinal, heading_path, section_no, text, token_count, char_start, char_end "
                "FROM chunks WHERE id = %s",
                [chunk_id],
            )
        ).fetchone()
        if chunk is None:
            raise HTTPException(404, "Chunk not found.")
        doc = await (
            await conn.execute(f"SELECT {_DOC_SELECT} FROM documents WHERE id = %s", [chunk["document_id"]])
        ).fetchone()
        neighbours = await (
            await conn.execute(
                "SELECT id, ordinal, heading_path, text FROM chunks WHERE document_id = %s AND ordinal IN (%s, %s)",
                [chunk["document_id"], chunk["ordinal"] - 1, chunk["ordinal"] + 1],
            )
        ).fetchall()
    by_ordinal = {n["ordinal"]: n for n in neighbours}
    return {
        **chunk,
        "document": doc,
        "prev": by_ordinal.get(chunk["ordinal"] - 1),
        "next": by_ordinal.get(chunk["ordinal"] + 1),
    }


_entities_cache: dict[str, Any] = {"at": 0.0, "value": None}


async def _entities() -> dict[str, Any]:
    now = time.monotonic()
    if _entities_cache["value"] is None or now - _entities_cache["at"] > COUNTS_TTL_S:
        async with connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT nullif(btrim(meta->>'entity'), '') AS entity, count(*) AS documents "
                    "FROM documents WHERE coalesce(meta->>'superseded_by', '') = '' "
                    "GROUP BY 1 ORDER BY 2 DESC, 1"
                )
            ).fetchall()
        value = {
            "items": [{"entity": r["entity"], "documents": int(r["documents"])} for r in rows if r["entity"]],
            "without_entity": sum(int(r["documents"]) for r in rows if not r["entity"]),
        }
        _entities_cache.update(at=now, value=value)
    return _entities_cache["value"]


@router.get("/entities", response_model=schemas.EntityList, tags=["corpus"])
async def list_entities() -> dict[str, Any]:
    """Regulated-entity types that documents are addressed to: the values of the `entity` filter.
    Counts exclude superseded versions. Documents with no entity pass every entity filter."""
    return await _entities()


async def _check_entity(body: schemas.SearchRequest | schemas.AskRequest) -> None:
    """An unknown entity would silently return only entity-less documents; reject it instead."""
    wanted = body.filters.entity if body.filters else None
    if not wanted:
        return
    known = {item["entity"].lower() for item in (await _entities())["items"]}
    unknown = [e for e in ([wanted] if isinstance(wanted, str) else wanted) if e.strip().lower() not in known]
    if unknown:
        raise HTTPException(422, f"Unknown entity {unknown[0]!r}. See GET /api/entities for the values.")


# ---- search and ask -----------------------------------------------------------------------------
@router.post(
    "/search",
    response_model=schemas.SearchResponse,
    response_model_exclude_unset=True,  # stages that did not run are absent; null fields stay null
    dependencies=[Depends(rate_limit)],
    tags=["ask"],
)
async def search(body: schemas.SearchRequest) -> dict[str, Any]:
    try:
        async with asyncio.timeout(SEARCH_TIMEOUT_S):
            await _check_entity(body)
            result = await retrieve(
                body.question,
                body.config,
                body.top_k,
                body.filters_dict(),
                include_superseded=body.include_superseded,
            )
    except TimeoutError:
        raise HTTPException(504, "Search timed out.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    payload = result.to_dict(stage_limit=body.stage_limit)
    return {k: payload[k] for k in ("config", "stages", "results", "timings_ms")}


def _sse(event: str, data: dict[str, Any]) -> ServerSentEvent:
    return ServerSentEvent(event=event, data=orjson.dumps(data).decode())


async def _log_query(request_id: str | None, body: schemas.AskRequest, answer: Answer) -> None:
    """One row per /api/ask. No IP address, no headers: only the question and what the system did."""
    try:
        async with connection() as conn:
            await conn.execute(
                "INSERT INTO query_log (request_id, question, config, filters, retrieved, abstained, abstain_reason, "
                "model, timings_ms, usage, answer_hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [
                    request_id,
                    answer.question,
                    answer.config,
                    Jsonb(
                        json.loads(body.filters.model_dump_json(exclude_none=True)) if body.filters else {}
                    ),
                    Jsonb(
                        [
                            {"chunk_id": h.chunk_id, "score": round(h.score, 6), "rank": h.rank}
                            for h in answer.context
                        ]
                    ),
                    answer.abstained,
                    answer.abstain_reason,
                    answer.model,
                    Jsonb(answer.timings_ms),
                    Jsonb(answer.usage),
                    hashlib.sha256(answer.answer_markdown.encode()).hexdigest(),
                ],
            )
    except Exception as exc:  # noqa: BLE001 - logging a query must never break the answer
        log.warning("query_log_failed", error=str(exc))


@router.post(
    "/ask",
    dependencies=[Depends(rate_limit)],
    tags=["ask"],
    response_class=EventSourceResponse,
    responses={
        200: {
            "description": "Server-Sent Events, in order: `stage` {name, hits:[HitLite], ms} (one per stage that ran), "
            "`context` {chunks:[Hit]}, `token` {text} (repeated; provisional text, before citation verification), "
            "`final` Answer (authoritative). On failure: `error` {message}, then the stream ends.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def ask(body: schemas.AskRequest, request: Request) -> EventSourceResponse:
    settings = get_settings()
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    await _check_entity(body)

    async def events() -> AsyncIterator[ServerSentEvent]:
        try:
            async for kind, payload in answer_events(
                body.question,
                body.config,
                filters=body.filters_dict(),
                include_superseded=body.include_superseded,
                llm=request.app.state.llm,
                llm_deadline_s=settings.llm_timeout_s,
            ):
                if kind == "stage":
                    yield _sse(
                        "stage",
                        {
                            "name": payload.name,
                            "hits": [hit_lite_to_dict(h) for h in payload.hits[:20]],
                            "ms": payload.ms,
                        },
                    )
                elif kind == "context":
                    yield _sse("context", {"chunks": [hit_to_dict(h) for h in payload]})
                elif kind == "token":
                    yield _sse("token", {"text": payload})
                elif kind == "final":
                    await _log_query(request_id, body, payload)
                    log.info(
                        "ask",
                        config=payload.config,
                        abstained=payload.abstained,
                        reason=payload.abstain_reason,
                        citations=len(payload.citations),
                        timings_ms=payload.timings_ms,
                        model=payload.model,
                    )
                    yield _sse("final", payload.to_dict())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the stream is already open: report in-band, then end
            log.exception("ask_failed")
            yield _sse("error", {"message": "Something went wrong while answering. Please try again."})

    return EventSourceResponse(
        events(), ping=15, headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


# ---- evals ----------------------------------------------------------------------------------------
# Run files are owned by the evals package; they are passed through untouched (including the
# `fake` and `status` flags, which the UI must show).
@router.get("/evals/runs", response_model=list[schemas.EvalRunSummary], tags=["evals"])
async def eval_runs() -> list[dict[str, Any]]:
    return await asyncio.to_thread(eval_store.list_runs)


@router.get("/evals/latest", tags=["evals"])
async def eval_latest() -> Any:
    try:
        run = await asyncio.to_thread(eval_store.latest_run)
    except (OSError, ValueError):
        log.exception("eval_run_unreadable", which="latest")
        raise HTTPException(500, "The headline evaluation run could not be read.") from None
    if run is None:
        raise HTTPException(404, "No evaluation run has been marked as the headline yet.")
    return run


@router.get("/evals/runs/{run_id}", tags=["evals"])
async def eval_run(run_id: str) -> Any:
    if run_id in ("latest", "calibration") or run_id.endswith(".calibration"):
        raise HTTPException(404, "Evaluation run not found.")  # bookkeeping files, not runs
    try:
        run = await asyncio.to_thread(eval_store.load_run, run_id)
    except (OSError, ValueError):
        log.exception("eval_run_unreadable", which=run_id)
        raise HTTPException(500, "This evaluation run could not be read.") from None
    if not isinstance(run, dict):
        raise HTTPException(404, "Evaluation run not found.")
    return run
