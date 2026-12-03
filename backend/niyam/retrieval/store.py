"""Postgres access for retrieval: dense search and chunk hydration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from .dbx import connection
from .filters import Filters

# pgvector caps an HNSW scan at ef_search results, and the default (40) is below our arm size (50).
EF_SEARCH_MIN = 100


@dataclass(slots=True)
class ChunkRow:
    chunk_id: int
    document_id: str
    title: str
    source_type: str
    department: str | None
    issued_on: date | None
    url: str
    heading_path: list[str]
    text: str
    embed_text: str
    entity: str | None = None  # documents.meta->>'entity'; None = applies to all
    superseded_by: str | None = None  # id of the newer version, when this document is an old one


async def dense_search(vector: np.ndarray, top_k: int, filters: Filters) -> list[tuple[int, float]]:
    """(chunk_id, cosine similarity) best first, from the HNSW index."""
    where, params = filters.sql("d")
    sql = (
        "SELECT c.id, 1 - (c.embedding <=> %s) AS score "
        "FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.embedding IS NOT NULL" + where + " ORDER BY c.embedding <=> %s LIMIT %s"
    )
    async with connection() as conn, conn.transaction():
        await conn.execute(f"SET LOCAL hnsw.ef_search = {max(EF_SEARCH_MIN, int(top_k) * 2)}")
        await conn.execute("SET LOCAL statement_timeout = '10s'")
        if not filters.is_empty:
            # keep scanning the graph until enough rows pass the filter (pgvector >= 0.8)
            await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        rows = await (await conn.execute(sql, [vector, *params, vector, top_k])).fetchall()
    hits = [(int(r["id"]), float(r["score"])) for r in rows]
    hits.sort(key=lambda h: (-h[1], h[0]))  # relaxed_order may return slightly out of order
    return hits


async def fetch_chunks(chunk_ids: list[int]) -> dict[int, ChunkRow]:
    if not chunk_ids:
        return {}
    sql = (
        "SELECT c.id, c.document_id, d.title, d.source_type, d.department, d.issued_on, d.url, "
        "c.heading_path, c.text, c.embed_text, nullif(btrim(d.meta->>'entity'), '') AS entity, "
        "nullif(d.meta->>'superseded_by', '') AS superseded_by "
        "FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.id = ANY(%s)"
    )
    async with connection() as conn:
        rows = await (await conn.execute(sql, [chunk_ids])).fetchall()
    return {
        int(r["id"]): ChunkRow(
            chunk_id=int(r["id"]),
            document_id=r["document_id"],
            title=r["title"],
            source_type=r["source_type"],
            department=r["department"],
            issued_on=r["issued_on"],
            url=r["url"],
            heading_path=list(r["heading_path"] or []),
            text=r["text"],
            embed_text=r["embed_text"],
            entity=r["entity"],
            superseded_by=r["superseded_by"],
        )
        for r in rows
    }
