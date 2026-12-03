"""Lexical retrieval behind one interface: true BM25 (bm25s, persisted) or Postgres full-text search."""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import structlog

from niyam.config import get_settings

from .dbx import connection, fetch_one
from .filters import Filters

log = structlog.get_logger(__name__)

INDEX_FORMAT = 2  # 2: adds the per-chunk entity and superseded arrays
_META = "niyam_meta.json"
_ARRAYS = "niyam_arrays.npz"


class LexicalIndex(Protocol):
    name: str
    built_at: datetime | None

    async def ensure_ready(self) -> None:
        """Load (or build) whatever the backend needs. Idempotent."""

    async def search(self, query: str, top_k: int, filters: Filters) -> list[tuple[int, float]]:
        """(chunk_id, score) best first; only chunks with a positive score."""


async def corpus_fingerprint() -> dict[str, Any]:
    """Cheap signature of what is indexed: a persisted BM25 index is stale when it differs."""
    async with connection() as conn:
        row = await fetch_one(conn, "SELECT count(*) AS n, coalesce(max(id), 0) AS max_id FROM chunks")
        docs = await fetch_one(
            conn,
            "SELECT md5(coalesce(string_agg(id || ':' || content_hash || ':' || coalesce(meta->>'entity', '') "
            "|| ':' || coalesce(meta->>'superseded_by', ''), ',' ORDER BY id), '')) AS h FROM documents",
        )
    return {"chunks": int(row["n"]), "max_chunk_id": int(row["max_id"]), "documents_hash": docs["h"]}


def _stemmer():
    import Stemmer

    return Stemmer.Stemmer("english")


def _tokenize_corpus(texts: list[str]):
    import bm25s

    return bm25s.tokenize(texts, stopwords="en", stemmer=_stemmer(), show_progress=False)


def tokenize_query(query: str) -> list[str]:
    import bm25s

    tokens = bm25s.tokenize(
        [query], stopwords="en", stemmer=_stemmer(), return_ids=False, show_progress=False
    )
    return list(tokens[0])


class Bm25sIndex:
    """BM25 (Lucene variant, k1=1.5, b=0.75) over chunks.embed_text, with the metadata needed to filter in memory."""

    name = "bm25s"

    def __init__(self, index_dir: Path | None = None) -> None:
        self.dir = Path(index_dir) if index_dir else get_settings().index_dir / "bm25"
        self.built_at: datetime | None = None
        self.fingerprint: dict[str, Any] | None = None
        self._bm25: Any = None
        self._vocab: set[str] = set()
        self._chunk_ids = np.zeros(0, dtype=np.int64)
        self._source_type = np.zeros(0, dtype="U32")
        self._department = np.zeros(0, dtype="U1")
        self._entity = np.zeros(0, dtype="U1")  # lower-cased, "" = no entity
        self._superseded = np.zeros(0, dtype=bool)
        self._issued = np.zeros(0, dtype=np.int32)  # date.toordinal(), 0 = unknown
        self._lock = threading.Lock()
        self._loaded = False

    # ---- build / persist / load -------------------------------------------------------------
    async def build(self) -> None:
        """Rebuild from the chunks table and persist atomically."""
        started = time.perf_counter()
        fingerprint = await corpus_fingerprint()
        ids: list[int] = []
        texts: list[str] = []
        source_types: list[str] = []
        departments: list[str] = []
        issued: list[int] = []
        entities: list[str] = []
        superseded: list[bool] = []
        async with connection() as conn, conn.transaction(), conn.cursor(name="bm25_build") as cur:
            cur.itersize = 2000
            await cur.execute(
                "SELECT c.id, c.embed_text, d.source_type, d.department, d.issued_on, "
                "d.meta->>'entity' AS entity, coalesce(d.meta->>'superseded_by', '') <> '' AS superseded "
                "FROM chunks c JOIN documents d ON d.id = c.document_id ORDER BY c.id"
            )
            async for row in cur:
                ids.append(row["id"])
                texts.append(row["embed_text"])
                source_types.append(row["source_type"])
                departments.append((row["department"] or "").lower())
                issued.append(row["issued_on"].toordinal() if row["issued_on"] else 0)
                entities.append((row["entity"] or "").strip().lower())
                superseded.append(bool(row["superseded"]))
        await asyncio.to_thread(
            self._index_and_save,
            ids,
            texts,
            source_types,
            departments,
            issued,
            entities,
            superseded,
            fingerprint,
        )
        log.info(
            "bm25_index_built",
            chunks=len(ids),
            seconds=round(time.perf_counter() - started, 2),
            dir=str(self.dir),
        )

    def _index_and_save(
        self, ids, texts, source_types, departments, issued, entities, superseded, fingerprint
    ) -> None:
        import bm25s

        bm25 = None
        if texts:
            bm25 = bm25s.BM25(method="lucene", k1=1.5, b=0.75)
            bm25.index(_tokenize_corpus(texts), show_progress=False)
        built_at = datetime.now(UTC)
        tmp = self.dir.with_name(self.dir.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        if bm25 is not None:
            bm25.save(str(tmp), show_progress=False)
        np.savez(
            tmp / _ARRAYS,
            chunk_ids=np.asarray(ids, dtype=np.int64),
            source_type=np.asarray(source_types, dtype=str),
            department=np.asarray(departments, dtype=str),
            issued=np.asarray(issued, dtype=np.int32),
            entity=np.asarray(entities, dtype=str),
            superseded=np.asarray(superseded, dtype=bool),
        )
        (tmp / _META).write_text(
            json.dumps(
                {
                    "format": INDEX_FORMAT,
                    "built_at": built_at.isoformat(),
                    "fingerprint": fingerprint,
                    "n": len(ids),
                }
            )
        )
        shutil.rmtree(self.dir, ignore_errors=True)
        tmp.rename(self.dir)
        self._load_from_disk()

    def _read_meta(self) -> dict[str, Any] | None:
        try:
            meta = json.loads((self.dir / _META).read_text())
        except (OSError, ValueError):
            return None
        return meta if meta.get("format") == INDEX_FORMAT else None

    def _load_from_disk(self) -> bool:
        import bm25s

        meta = self._read_meta()
        if meta is None:
            return False
        arrays = np.load(self.dir / _ARRAYS)
        bm25 = bm25s.BM25.load(str(self.dir), show_progress=False) if meta["n"] else None
        with self._lock:
            self._bm25 = bm25
            self._vocab = set(bm25.vocab_dict) if bm25 is not None else set()
            self._chunk_ids = arrays["chunk_ids"]
            self._source_type = arrays["source_type"]
            self._department = arrays["department"]
            self._issued = arrays["issued"]
            self._entity = arrays["entity"]
            self._superseded = arrays["superseded"]
            self.built_at = datetime.fromisoformat(meta["built_at"])
            self.fingerprint = meta["fingerprint"]
            self._loaded = True
        return True

    async def is_stale(self) -> bool:
        meta = self._read_meta()
        return meta is None or meta["fingerprint"] != await corpus_fingerprint()

    async def ensure_ready(self) -> None:
        """Load the persisted index if it matches the chunks table, otherwise rebuild it."""
        current = await corpus_fingerprint()
        if self._loaded and self.fingerprint == current:
            return
        meta = self._read_meta()
        if meta is not None and meta["fingerprint"] == current:
            await asyncio.to_thread(self._load_from_disk)
            log.info("bm25_index_loaded", chunks=meta["n"], built_at=meta["built_at"])
        else:
            log.info("bm25_index_stale", reason="missing" if meta is None else "fingerprint_changed")
            await self.build()

    # ---- search -----------------------------------------------------------------------------
    def _mask(self, filters: Filters) -> np.ndarray | None:
        if filters.is_empty:
            return None
        mask = np.ones(len(self._chunk_ids), dtype=bool)
        if not filters.include_superseded:
            mask &= ~self._superseded
        if filters.source_type:
            mask &= np.isin(self._source_type, filters.source_type)
        if filters.department:
            mask &= np.isin(self._department, [d.lower() for d in filters.department])
        if filters.issued_from:
            mask &= self._issued >= filters.issued_from.toordinal()
        if filters.issued_to:
            mask &= (self._issued > 0) & (self._issued <= filters.issued_to.toordinal())
        if filters.entity:
            mask &= (self._entity == "") | np.isin(self._entity, [e.lower() for e in filters.entity])
        return mask

    def search_sync(self, query: str, top_k: int, filters: Filters | None = None) -> list[tuple[int, float]]:
        filters = filters or Filters()
        with self._lock:
            bm25, vocab = self._bm25, self._vocab
        if bm25 is None or top_k <= 0:
            return []
        tokens = [t for t in tokenize_query(query) if t in vocab]
        if not tokens:
            return []
        scores = np.asarray(bm25.get_scores(tokens), dtype=np.float32)
        mask = self._mask(filters)
        if mask is not None:
            scores = np.where(mask, scores, 0.0)
        k = min(top_k, len(scores))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.lexsort((self._chunk_ids[top], -scores[top]))]
        return [(int(self._chunk_ids[i]), float(scores[i])) for i in top if scores[i] > 0]

    async def search(self, query: str, top_k: int, filters: Filters) -> list[tuple[int, float]]:
        return await asyncio.to_thread(self.search_sync, query, top_k, filters)


class PgFtsIndex:
    """Fallback: Postgres full-text search over chunks.tsv (ts_rank_cd; not BM25). Terms are OR-ed,
    because a natural-language question AND-ed term by term matches almost nothing."""

    name = "pg_fts"

    def __init__(self) -> None:
        self.built_at: datetime | None = None

    async def ensure_ready(self) -> None:
        self.built_at = None  # the GIN index is maintained by Postgres; nothing to build

    async def search(self, query: str, top_k: int, filters: Filters) -> list[tuple[int, float]]:
        where, params = filters.sql("d")
        sql = (
            "WITH q AS (SELECT nullif(replace(plainto_tsquery('english', %s)::text, '&', '|'), '') AS t) "
            "SELECT c.id, ts_rank_cd(c.tsv, to_tsquery('english', q.t), 32) AS score "
            "FROM q, chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE q.t IS NOT NULL AND c.tsv @@ to_tsquery('english', q.t)"
            + where
            + " ORDER BY score DESC, c.id LIMIT %s"
        )
        async with connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '10s'")
            rows = await (await conn.execute(sql, [query, *params, top_k])).fetchall()
        return [(int(r["id"]), float(r["score"])) for r in rows if r["score"] > 0]


_index: LexicalIndex | None = None


def get_lexical_index() -> LexicalIndex:
    """The backend selected by LEXICAL_BACKEND, one instance per process."""
    global _index
    backend = get_settings().lexical_backend
    if (
        _index is None
        or _index.name != backend
        or (isinstance(_index, Bm25sIndex) and _index.dir != get_settings().index_dir / "bm25")
    ):
        _index = Bm25sIndex() if backend == "bm25s" else PgFtsIndex()
    return _index


async def build_bm25_index() -> Bm25sIndex:
    """Rebuild and persist the BM25 index from the chunks table (ingest calls this after `load`)."""
    index = get_lexical_index()
    if not isinstance(index, Bm25sIndex):
        index = Bm25sIndex()
    await index.build()
    return index
