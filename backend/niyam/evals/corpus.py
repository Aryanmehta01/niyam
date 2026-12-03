"""Read-only corpus access for the linter, the runner and the authoring sampler.

``DbCorpus`` reads Postgres synchronously (the eval CLI is a batch tool); ``MemoryCorpus`` backs tests and
the fake end-to-end demo. Neither writes anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from niyam.evals.text import normalize_ws


@dataclass(slots=True)
class CorpusChunk:
    id: int
    document_id: str
    ordinal: int
    heading_path: list[str]
    text: str
    token_count: int
    section_no: str | None = None
    char_start: int | None = None
    char_end: int | None = None


@dataclass(slots=True)
class CorpusDocument:
    id: str
    source_type: str
    title: str
    department: str | None = None
    issued_on: date | None = None
    url: str = ""
    reference_no: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class Corpus(Protocol):
    def counts(self) -> dict[str, int]: ...
    def document(self, doc_id: str) -> CorpusDocument | None: ...
    def chunks_of(self, doc_id: str) -> list[CorpusChunk]: ...
    def all_documents(self) -> list[CorpusDocument]: ...
    def all_chunks(self) -> list[CorpusChunk]: ...


def reconstruct_text(chunks: list[CorpusChunk]) -> list[str]:
    """Candidate full texts of a document rebuilt from its chunks.

    1. If every chunk has char offsets, overlay them on one buffer (overlap collapses correctly).
    2. Always also offer the ordinal-ordered join (works when offsets are absent or refer to another text).
    Lint searches the passage in each candidate and, failing that, inside each single chunk."""
    chunks = sorted(chunks, key=lambda c: c.ordinal)
    out: list[str] = []
    if chunks and all(c.char_start is not None and c.char_end is not None for c in chunks):
        size = max(c.char_end or 0 for c in chunks)
        buf = [" "] * size
        ok = True
        for c in chunks:
            s, e = c.char_start or 0, c.char_end or 0
            if e - s != len(c.text):
                ok = False  # offsets are into a different rendering; don't trust the overlay
                break
            buf[s:e] = list(c.text)
        if ok:
            out.append("".join(buf))
    out.append("\n".join(c.text for c in chunks))
    return out


def passage_in_document(passage: str, chunks: list[CorpusChunk]) -> bool:
    p = normalize_ws(passage)
    cands = reconstruct_text(chunks) + [c.text for c in chunks]
    return any(p in normalize_ws(t) for t in cands)


class MemoryCorpus:
    def __init__(self, documents: list[CorpusDocument], chunks: list[CorpusChunk]):
        self._docs = {d.id: d for d in documents}
        self._chunks = sorted(chunks, key=lambda c: (c.document_id, c.ordinal))

    def counts(self) -> dict[str, int]:
        return {"documents": len(self._docs), "chunks": len(self._chunks)}

    def document(self, doc_id: str) -> CorpusDocument | None:
        return self._docs.get(doc_id)

    def chunks_of(self, doc_id: str) -> list[CorpusChunk]:
        return [c for c in self._chunks if c.document_id == doc_id]

    def all_documents(self) -> list[CorpusDocument]:
        return list(self._docs.values())

    def all_chunks(self) -> list[CorpusChunk]:
        return list(self._chunks)


class DbCorpus:
    """Synchronous psycopg reader. Connects lazily; raises on first use if the DB is unreachable."""

    def __init__(self, dsn: str | None = None):
        from niyam.config import get_settings

        self.dsn = dsn or get_settings().database_url
        self._conn: Any = None
        self._chunk_cache: dict[str, list[CorpusChunk]] = {}

    def _c(self) -> Any:
        if self._conn is None:
            import psycopg
            from psycopg.rows import dict_row

            self._conn = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row, connect_timeout=5)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def counts(self) -> dict[str, int]:
        row = (
            self._c()
            .execute(
                "SELECT (SELECT count(*) FROM documents) AS documents, (SELECT count(*) FROM chunks) AS chunks"
            )
            .fetchone()
        )
        return {"documents": int(row["documents"]), "chunks": int(row["chunks"])}

    @staticmethod
    def _doc(r: dict[str, Any]) -> CorpusDocument:
        return CorpusDocument(
            id=r["id"],
            source_type=r["source_type"],
            title=r["title"],
            department=r["department"],
            issued_on=r["issued_on"],
            url=r["url"],
            reference_no=r["reference_no"],
            meta=r["meta"] or {},
        )

    @staticmethod
    def _chunk(r: dict[str, Any]) -> CorpusChunk:
        return CorpusChunk(
            id=int(r["id"]),
            document_id=r["document_id"],
            ordinal=r["ordinal"],
            heading_path=list(r["heading_path"] or []),
            text=r["text"],
            token_count=r["token_count"],
            section_no=r["section_no"],
            char_start=r["char_start"],
            char_end=r["char_end"],
        )

    _DOC_COLS = "id, source_type, title, department, issued_on, url, reference_no, meta"
    _CHUNK_COLS = (
        "id, document_id, ordinal, heading_path, section_no, text, token_count, char_start, char_end"
    )

    def document(self, doc_id: str) -> CorpusDocument | None:
        r = self._c().execute(f"SELECT {self._DOC_COLS} FROM documents WHERE id = %s", (doc_id,)).fetchone()
        return self._doc(r) if r else None

    def chunks_of(self, doc_id: str) -> list[CorpusChunk]:
        if doc_id not in self._chunk_cache:
            rows = (
                self._c()
                .execute(
                    f"SELECT {self._CHUNK_COLS} FROM chunks WHERE document_id = %s ORDER BY ordinal",
                    (doc_id,),
                )
                .fetchall()
            )
            self._chunk_cache[doc_id] = [self._chunk(r) for r in rows]
        return self._chunk_cache[doc_id]

    def all_documents(self) -> list[CorpusDocument]:
        rows = self._c().execute(f"SELECT {self._DOC_COLS} FROM documents ORDER BY id").fetchall()
        return [self._doc(r) for r in rows]

    def all_chunks(self) -> list[CorpusChunk]:
        rows = (
            self._c()
            .execute(f"SELECT {self._CHUNK_COLS} FROM chunks ORDER BY document_id, ordinal")
            .fetchall()
        )
        return [self._chunk(r) for r in rows]

    def chunks_by_ids(self, ids: list[int]) -> dict[int, CorpusChunk]:
        if not ids:
            return {}
        rows = (
            self._c()
            .execute(f"SELECT {self._CHUNK_COLS} FROM chunks WHERE id = ANY(%s)", (list(ids),))
            .fetchall()
        )
        return {int(r["id"]): self._chunk(r) for r in rows}

    def search_text(self, phrase: str, limit: int = 20) -> list[dict[str, Any]]:
        """Case-insensitive substring + full-text search, for verifying unanswerable questions."""
        rows = (
            self._c()
            .execute(
                """
            SELECT c.id, c.document_id, d.title, c.heading_path, left(c.text, 300) AS snippet
            FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE c.text ILIKE %(like)s OR c.tsv @@ websearch_to_tsquery('english', %(q)s)
            ORDER BY (c.text ILIKE %(like)s) DESC, ts_rank(c.tsv, websearch_to_tsquery('english', %(q)s)) DESC
            LIMIT %(limit)s
            """,
                {"like": f"%{phrase}%", "q": phrase, "limit": limit},
            )
            .fetchall()
        )
        return list(rows)
