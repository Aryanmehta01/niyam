"""The ingest stages. Each one is resumable and idempotent: it skips any document whose inputs (and
code version) have not changed since its output was written, so re-running a stage is a no-op.

Files under data/processed/:
    catalog.jsonl            candidates from the listings (excluded ones carry the reason)
    crawl_report.json        listing counts, exclusions, fetch failures
    docs/<id>.json           ParsedDocument + parser version + sha256 of the raw HTML
    parse_report.json        per-document parse status (ok / withdrawn / empty / no_body / error)
    chunks/<id>.json         ChunkRecords + chunker version + sha256 of the parsed document
    embeddings/<id>.npy      float32 (n_chunks, 384), L2-normalised; <id>.json holds the input hash
    corpus_stats.json        served by GET /api/corpus/stats
    timings.json             wall time of the last run of every stage
"""

from __future__ import annotations

import asyncio
import gzip
import json
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from rich.console import Console

from niyam.config import get_settings
from niyam.types import ChunkRecord, ParsedDocument

from . import crawl as C
from .chunker import CHUNKER_VERSION, Chunker
from .http import PoliteClient, cache_key
from .parse import PARSER_VERSION, ParseResult, doc_from_dict, doc_to_dict, parse_document, sha256

console = Console(stderr=True)


# ---- paths -------------------------------------------------------------------------------------
class Paths:
    def __init__(self) -> None:
        s = get_settings()
        self.raw = s.raw_dir
        self.processed = s.processed_dir
        self.docs = self.processed / "docs"
        self.chunks = self.processed / "chunks"
        self.emb = self.processed / "embeddings"
        self.index = s.index_dir
        for p in (self.raw, self.processed, self.docs, self.chunks, self.emb, self.index):
            p.mkdir(parents=True, exist_ok=True)


def _write_json(path: Path, obj: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
    tmp.replace(path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def record_timing(paths: Paths, stage: str, seconds: float, extra: dict[str, Any] | None = None) -> None:
    f = paths.processed / "timings.json"
    data = _read_json(f) if f.exists() else {}
    data[stage] = {
        "seconds": round(seconds, 1),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        **(extra or {}),
    }
    _write_json(f, data)


def selected(paths: Paths, limit: int | None) -> list[C.CatalogEntry]:
    entries = C.load_catalog(paths.processed)
    if not entries:
        raise SystemExit("no catalog yet: run `python -m niyam.ingest crawl` first")
    return C.stratified(entries, limit)


# ---- crawl -------------------------------------------------------------------------------------
def stage_crawl(
    paths: Paths,
    *,
    limit: int | None,
    include_amendments: bool,
    include_notices: bool,
    refresh_listings: bool,
    since: int,
    enumerate_only: bool = False,
) -> dict[str, Any]:
    client = PoliteClient(paths.raw)
    try:
        years = tuple(y for y in C.NOTIFICATION_YEARS if y >= since) or (since,)
        entries, report = C.enumerate_corpus(
            client,
            include_amendments=include_amendments,
            include_notices=include_notices,
            refresh_listings=refresh_listings,
            notification_years=years,
        )
        cat = C.catalog_path(paths.processed)
        tmp = cat.with_suffix(".tmp")
        tmp.write_text("".join(e.to_json() + "\n" for e in entries))
        tmp.replace(cat)
        included = [e for e in entries if e.excluded is None]
        console.print(
            f"catalog: {len(entries)} candidates, {len(included)} in scope {report['included_by_type']}; "
            f"excluded {report['excluded_by_reason']}"
        )
        report["listing_requests_made"] = client.requests_made
        if not enumerate_only:
            todo = C.stratified(included, limit)
            report["details"] = C.fetch_details(client, todo)
        report["requests_made_this_run"] = client.requests_made
        report["bytes_on_wire_this_run"] = client.bytes_on_wire
        old = paths.processed / "crawl_report.json"
        prev_failures = (_read_json(old).get("details") or {}).get("failures", {}) if old.exists() else {}
        if "details" in report and prev_failures:
            # Keep failures from earlier runs that are still not in the cache.
            for k, v in prev_failures.items():
                e = next((x for x in included if x.id == k), None)
                if e is not None and not client.is_cached("GET", e.url):
                    report["details"]["failures"].setdefault(k, v)
        _write_json(old, report)
        return report
    finally:
        client.close()


# ---- parse -------------------------------------------------------------------------------------
def stage_parse(paths: Paths, *, limit: int | None, force: bool = False) -> dict[str, Any]:
    client = PoliteClient(paths.raw, offline=True)
    entries = selected(paths, limit)
    statuses: Counter[str] = Counter()
    details: dict[str, dict[str, Any]] = {}
    report_path = paths.processed / "parse_report.json"
    previous = _read_json(report_path).get("documents", {}) if report_path.exists() else {}
    skipped = 0
    for e in entries:
        key = cache_key("GET", e.url)
        rec = client.manifest.get(key)
        if rec is None:
            statuses["not_fetched"] += 1
            details[e.id] = {"status": "not_fetched"}
            continue
        if rec["status"] != 200:
            statuses["http_error"] += 1
            details[e.id] = {"status": "http_error", "reason": f"HTTP {rec['status']}"}
            continue
        out = paths.docs / f"{e.id}.json"
        raw_sha = rec["sha256"]
        catalog_sha = sha256(e.to_json())
        prev = previous.get(e.id)
        unchanged = (
            not force
            and prev
            and prev.get("raw_sha256") == raw_sha
            and prev.get("catalog_sha256") == catalog_sha
            and prev.get("parser_version") == PARSER_VERSION
        )
        if unchanged and prev is not None and (prev["status"] != "ok" or out.exists()):
            statuses[prev["status"]] += 1
            details[e.id] = prev
            skipped += 1
            continue
        resp = client.cached("GET", e.url)
        assert resp is not None
        try:
            result = parse_document(resp.text, e)
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the run
            result = ParseResult("error", reason=f"{type(exc).__name__}: {exc}")
        info = {
            "status": result.status,
            "raw_sha256": raw_sha,
            "catalog_sha256": catalog_sha,
            "parser_version": PARSER_VERSION,
        }
        if result.reason:
            info["reason"] = result.reason
        if result.doc is not None:
            doc = result.doc
            doc.meta["fetched_at"] = rec["fetched_at"]
            info.update({"blocks": len(doc.blocks), "chars": doc.meta.get("chars")})
            _write_json(
                out, {"parser_version": PARSER_VERSION, "raw_sha256": raw_sha, "doc": doc_to_dict(doc)}
            )
        elif out.exists():
            out.unlink()  # e.g. a page that is now withdrawn
        statuses[result.status] += 1
        details[e.id] = info
    if limit is None:
        # Forget documents that left the catalog.
        keep = {e.id for e in entries}
        for f in paths.docs.glob("*.json"):
            if f.stem not in keep:
                f.unlink()
        all_details = details
    else:
        all_details = {**previous, **details}
    report = {
        "parser_version": PARSER_VERSION,
        "status_counts": dict(Counter(d["status"] for d in all_details.values())),
        "documents": all_details,
    }
    _write_json(report_path, report)
    console.print(f"parse: {dict(statuses)} ({skipped} unchanged)")
    return {"status_counts": dict(statuses), "unchanged": skipped}


def iter_docs(paths: Paths, limit: int | None) -> Iterator[tuple[str, Path]]:
    for e in selected(paths, limit):
        f = paths.docs / f"{e.id}.json"
        if f.exists():
            yield e.id, f


def load_doc(path: Path) -> ParsedDocument:
    return doc_from_dict(_read_json(path)["doc"])


# ---- chunk -------------------------------------------------------------------------------------
def chunk_to_dict(c: ChunkRecord) -> dict[str, Any]:
    return asdict(c)


def chunk_from_dict(d: dict[str, Any]) -> ChunkRecord:
    return ChunkRecord(**d)


def stage_chunk(paths: Paths, *, limit: int | None, force: bool = False) -> dict[str, Any]:
    chunker = Chunker()
    n_docs = n_chunks = skipped = 0
    keep: set[str] = set()
    for doc_id, f in iter_docs(paths, limit):
        keep.add(doc_id)
        doc_sha = sha256(f.read_bytes())
        out = paths.chunks / f"{doc_id}.json"
        if not force and out.exists():
            prev = _read_json(out)
            if prev.get("doc_sha256") == doc_sha and prev.get("chunker_version") == CHUNKER_VERSION:
                skipped += 1
                n_chunks += len(prev["chunks"])
                n_docs += 1
                continue
        doc = load_doc(f)
        chunks = chunker.chunk(doc)
        _write_json(
            out,
            {
                "chunker_version": CHUNKER_VERSION,
                "doc_sha256": doc_sha,
                "chunks": [chunk_to_dict(c) for c in chunks],
            },
        )
        n_docs += 1
        n_chunks += len(chunks)
    if limit is None:
        for f in paths.chunks.glob("*.json"):
            if f.stem not in keep:
                f.unlink()
    console.print(f"chunk: {n_docs} documents, {n_chunks} chunks ({skipped} documents unchanged)")
    return {"documents": n_docs, "chunks": n_chunks, "unchanged": skipped}


def load_chunks(paths: Paths, doc_id: str) -> tuple[dict[str, Any], list[ChunkRecord]]:
    data = _read_json(paths.chunks / f"{doc_id}.json")
    return data, [chunk_from_dict(c) for c in data["chunks"]]


# ---- embed -------------------------------------------------------------------------------------
def _embed_hash(texts: list[str], model: str) -> str:
    return sha256(model + "\x00" + "\x00\x01".join(texts))


def stage_embed(
    paths: Paths, *, limit: int | None, batch_size: int = 32, flush_every: int = 256
) -> dict[str, Any]:
    """Embeds chunk.embed_text with the shared fastembed model. Texts from several small documents
    are pooled into one flush so batches stay full; memory holds at most `flush_every` texts."""
    model = get_settings().embedding_model
    todo: list[tuple[str, list[str], str]] = []
    skipped = 0
    keep: set[str] = set()
    for doc_id, _ in iter_docs(paths, limit):
        cf = paths.chunks / f"{doc_id}.json"
        if not cf.exists():
            continue
        keep.add(doc_id)
        texts = [c["embed_text"] for c in _read_json(cf)["chunks"]]
        h = _embed_hash(texts, model)
        meta_f = paths.emb / f"{doc_id}.json"
        if (
            meta_f.exists()
            and (paths.emb / f"{doc_id}.npy").exists()
            and _read_json(meta_f).get("embed_sha256") == h
        ):
            skipped += 1
            continue
        todo.append((doc_id, texts, h))
    if limit is None:
        for f in list(paths.emb.glob("*.npy")) + list(paths.emb.glob("*.json")):
            if f.stem not in keep:
                f.unlink()
    total = sum(len(t) for _, t, _ in todo)
    console.print(f"embed: {len(todo)} documents ({total} chunks) to embed, {skipped} unchanged")
    if not todo:
        return {"embedded_chunks": 0, "documents": 0, "unchanged": skipped, "seconds": 0.0}
    from niyam.retrieval.embedder import get_embedder

    embedder = get_embedder()
    started = time.monotonic()
    done = 0
    pending: list[tuple[str, list[str], str]] = []
    pending_n = 0

    def flush() -> None:
        nonlocal done, pending, pending_n
        texts = [t for _, ts, _ in pending for t in ts]
        vecs = (
            embedder.embed_passages(texts, batch_size=batch_size) if texts else np.zeros((0, 384), np.float32)
        )
        i = 0
        for doc_id, ts, h in pending:
            arr = np.ascontiguousarray(vecs[i : i + len(ts)], dtype=np.float32)
            i += len(ts)
            np.save(paths.emb / f"{doc_id}.npy", arr)
            _write_json(paths.emb / f"{doc_id}.json", {"model": model, "embed_sha256": h, "n": len(ts)})
        done += len(texts)
        el = time.monotonic() - started
        console.print(f"  embedded {done}/{total} chunks ({done / max(el, 1e-9):.1f}/s)")
        pending, pending_n = [], 0

    for item in todo:
        pending.append(item)
        pending_n += len(item[1])
        if pending_n >= flush_every:
            flush()
    if pending:
        flush()
    secs = time.monotonic() - started
    return {
        "embedded_chunks": done,
        "documents": len(todo),
        "unchanged": skipped,
        "seconds": round(secs, 1),
        "chunks_per_second": round(done / max(secs, 1e-9), 1),
    }


# ---- load --------------------------------------------------------------------------------------
_DOC_COLS = (
    "id",
    "source_type",
    "rbi_id",
    "title",
    "department",
    "reference_no",
    "issued_on",
    "url",
    "pdf_url",
    "content_hash",
    "n_chunks",
    "fetched_at",
    "meta",
)


def stage_load(paths: Paths, *, limit: int | None, prune: bool = False) -> dict[str, Any]:
    import psycopg
    from pgvector.psycopg import register_vector
    from psycopg.types.json import Jsonb

    settings = get_settings()
    inserted_docs = unchanged = n_chunks = 0
    present: set[str] = set()
    with psycopg.connect(settings.database_url) as conn:
        register_vector(conn)
        existing: dict[str, str] = dict(conn.execute("SELECT id, content_hash FROM documents").fetchall())
        for doc_id, df in iter_docs(paths, limit):
            cf, ef = paths.chunks / f"{doc_id}.json", paths.emb / f"{doc_id}.npy"
            if not cf.exists() or not ef.exists():
                continue
            present.add(doc_id)
            doc_raw = df.read_bytes()
            cdata, chunks = load_chunks(paths, doc_id)
            emb_meta = _read_json(paths.emb / f"{doc_id}.json")
            content_hash = sha256(
                sha256(doc_raw)
                + sha256(json.dumps(cdata["chunks"], sort_keys=True, ensure_ascii=False))
                + emb_meta["embed_sha256"]
            )
            if existing.get(doc_id) == content_hash:
                unchanged += 1
                continue
            vecs = np.load(ef)
            if (
                len(vecs) != len(chunks)
                or _embed_hash([c.embed_text for c in chunks], emb_meta["model"]) != emb_meta["embed_sha256"]
            ):
                console.print(f"[yellow]load: embeddings of {doc_id} are stale; run `embed` first (skipped)")
                continue
            doc = load_doc(df)
            fetched_at = doc.meta.get("fetched_at")
            with conn.transaction():
                conn.execute(
                    "INSERT INTO documents (id, source_type, rbi_id, title, department, reference_no, issued_on, url, pdf_url,"
                    " content_hash, n_chunks, fetched_at, meta) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                    " ON CONFLICT (id) DO UPDATE SET source_type=EXCLUDED.source_type, rbi_id=EXCLUDED.rbi_id,"
                    " title=EXCLUDED.title, department=EXCLUDED.department, reference_no=EXCLUDED.reference_no,"
                    " issued_on=EXCLUDED.issued_on, url=EXCLUDED.url, pdf_url=EXCLUDED.pdf_url,"
                    " content_hash=EXCLUDED.content_hash, n_chunks=EXCLUDED.n_chunks, fetched_at=EXCLUDED.fetched_at,"
                    " meta=EXCLUDED.meta",
                    (
                        doc.id,
                        doc.source_type,
                        doc.rbi_id,
                        doc.title,
                        doc.department,
                        doc.reference_no,
                        doc.issued_on,
                        doc.url,
                        doc.pdf_url,
                        content_hash,
                        len(chunks),
                        fetched_at or datetime.now(UTC),
                        Jsonb(doc.meta),
                    ),
                )
                conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc.id,))
                with conn.cursor() as cur:
                    cur.executemany(
                        "INSERT INTO chunks (document_id, ordinal, heading_path, section_no, text, embed_text, token_count,"
                        " char_start, char_end, embedding, meta) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        [
                            (
                                c.document_id,
                                c.ordinal,
                                c.heading_path,
                                c.section_no,
                                c.text,
                                c.embed_text,
                                c.token_count,
                                c.char_start,
                                c.char_end,
                                vecs[i],
                                Jsonb(c.meta),
                            )
                            for i, c in enumerate(chunks)
                        ],
                    )
            inserted_docs += 1
            n_chunks += len(chunks)
        pruned = 0
        if prune and limit is None:
            stale = [d for d in existing if d not in present]
            if stale:
                with conn.transaction():
                    pruned = conn.execute("DELETE FROM documents WHERE id = ANY(%s)", (stale,)).rowcount
        conn.commit()
    console.print(
        f"load: {inserted_docs} documents written ({n_chunks} chunks), {unchanged} unchanged, {pruned} pruned"
    )
    return {
        "written_documents": inserted_docs,
        "written_chunks": n_chunks,
        "unchanged": unchanged,
        "pruned": pruned,
    }


# ---- index -------------------------------------------------------------------------------------
def stage_versions(paths: Paths, today: date | None = None) -> dict[str, Any]:
    """Mark superseded documents in documents.meta (see versions.py). Metadata only; idempotent."""
    import psycopg
    from psycopg.types.json import Jsonb

    from .versions import META_KEYS, decide

    files = sorted(paths.docs.glob("*.json"))

    def full() -> Iterator[dict[str, Any]]:
        for f in files:
            yield _read_json(f)["doc"]

    infos = [{k: v for k, v in d.items() if k != "blocks"} for d in full()]
    run_date = today or date.today()
    wanted, groups = decide(infos, full(), run_date)

    changed = 0
    with psycopg.connect(get_settings().database_url) as conn:
        current = {
            did: {k: meta[k] for k in META_KEYS if k in meta}
            for did, meta in conn.execute("SELECT id, meta FROM documents").fetchall()
        }
        with conn.transaction():
            for did, have in current.items():
                want = wanted.get(did, {})
                if have == want:
                    continue
                conn.execute(
                    "UPDATE documents SET meta = (meta - %s::text[]) || %s WHERE id = %s",
                    (list(META_KEYS), Jsonb(want), did),
                )
                changed += 1
    marked = {k: v for k, v in wanted.items() if v.get("superseded_by")}
    pending = {k: v["pending_superseded_by"] for k, v in wanted.items() if v.get("pending_superseded_by")}
    titles = {i["id"]: i["title"] for i in infos}
    report: dict[str, Any] = {
        "run_date": run_date.isoformat(),
        "meta_keys": list(META_KEYS),
        "superseded": len(marked),
        "superseded_by_source": dict(Counter(v["superseded_source"] for v in marked.values())),
        "pending": pending,
        "marked": {
            k: {
                "title": titles[k],
                **{
                    x: v[x]
                    for x in (
                        "superseded_by",
                        "superseded_by_all",
                        "superseded_source",
                        "superseded_evidence",
                    )
                },
                **({"superseded_from": v["superseded_from"]} if v.get("superseded_from") else {}),
            }
            for k, v in sorted(marked.items())
        },
        "document_kind": {k: v["document_kind"] for k, v in sorted(wanted.items()) if v.get("document_kind")},
        "same_title_groups": [asdict(g) for g in groups],
    }
    f = paths.processed / "versions_report.json"
    if not f.exists() or _read_json(f) != json.loads(json.dumps(report, default=str)):
        _write_json(f, report)
    console.print(
        f"versions: {len(marked)} superseded {report['superseded_by_source']}, "
        f"{len(pending)} pending, {changed} documents updated"
    )
    return {"superseded": len(marked), "updated": changed}


def stage_index(force: bool = False) -> dict[str, Any]:
    """BM25 via the retrieval package's builder (one on-disk format, owned by retrieval)."""

    async def run() -> dict[str, Any]:
        from niyam.db import close_pool, open_pool
        from niyam.retrieval.lexical import Bm25sIndex, build_bm25_index

        await open_pool(min_size=1, max_size=2)
        try:
            idx = Bm25sIndex()
            if not force and not await idx.is_stale():
                console.print("index: BM25 index is up to date")
                return {"rebuilt": False}
            t = time.monotonic()
            built = await build_bm25_index()
            return {"rebuilt": True, "seconds": round(time.monotonic() - t, 1), "dir": str(built.dir)}
        finally:
            await close_pool()

    return asyncio.run(run())


# ---- stats -------------------------------------------------------------------------------------
TOKEN_BUCKETS = [0, 50, 80, 100, 150, 200, 250, 300, 350, 400, 450, 500, 520, 10_000]


def stage_stats(paths: Paths) -> dict[str, Any]:
    import psycopg

    settings = get_settings()
    with psycopg.connect(settings.database_url) as conn:
        q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
        by_type: dict[str, int] = dict(q("SELECT source_type, count(*) FROM documents GROUP BY 1 ORDER BY 1"))
        chunks_by_type: dict[str, int] = dict(
            q(
                "SELECT d.source_type, count(*) FROM chunks c JOIN documents d ON d.id=c.document_id GROUP BY 1 ORDER BY 1"
            )
        )
        by_year = {
            str(int(y)) if y else "unknown": n
            for y, n in q(
                "SELECT extract(year FROM issued_on), count(*) FROM documents GROUP BY 1 ORDER BY 1"
            )
        }
        by_dept: dict[str, int] = dict(
            q("SELECT coalesce(department,'unknown'), count(*) FROM documents GROUP BY 1 ORDER BY 2 DESC")
        )
        by_entity: dict[str, int] = dict(
            q("SELECT coalesce(meta->>'entity','(none)'), count(*) FROM documents GROUP BY 1 ORDER BY 2 DESC")
        )
        n_docs, n_chunks, n_tokens, null_emb = q(
            "SELECT (SELECT count(*) FROM documents), count(*), coalesce(sum(token_count),0), count(*) FILTER (WHERE embedding IS NULL) FROM chunks"
        )[0]
        toks = [r[0] for r in q("SELECT token_count FROM chunks")]
        pct = q(
            "SELECT percentile_cont(ARRAY[0.05,0.25,0.5,0.75,0.95]) WITHIN GROUP (ORDER BY token_count), min(token_count), max(token_count), avg(token_count) FROM chunks"
        )[0]
        gaps = q(
            "SELECT count(*) FILTER (WHERE jsonb_array_length(coalesce(meta->'annex_pdfs','[]'::jsonb))>0),"
            " coalesce(sum(jsonb_array_length(coalesce(meta->'annex_pdfs','[]'::jsonb))),0),"
            " count(*) FILTER (WHERE (meta->>'has_formula_images')::boolean),"
            " coalesce(sum((meta->>'n_images')::int),0),"
            " count(*) FILTER (WHERE (meta->>'has_covering_letter')::boolean),"
            " count(*) FILTER (WHERE (meta->>'legacy')::boolean),"
            " count(*) FILTER (WHERE (meta->>'standalone')::boolean),"
            " coalesce(sum((meta->>'chars')::bigint),0) FROM documents"
        )[0]
        latest = q("SELECT max(issued_on), min(issued_on), max(fetched_at) FROM documents")[0]
        superseded: dict[str, int] = dict(
            q(
                "SELECT meta->>'superseded_source', count(*) FROM documents"
                " WHERE meta ? 'superseded_by' GROUP BY 1 ORDER BY 1"
            )
        )
        superseded_chunks = q(
            "SELECT count(*) FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.meta ? 'superseded_by'"
        )[0][0]
        pending = q("SELECT count(*) FROM documents WHERE meta ? 'pending_superseded_by'")[0][0]
    hist = []
    for lo, hi in zip(TOKEN_BUCKETS, TOKEN_BUCKETS[1:], strict=False):
        hist.append({"min": lo, "max": hi, "count": sum(1 for t in toks if lo <= t < hi)})
    crawl = (
        _read_json(paths.processed / "crawl_report.json")
        if (paths.processed / "crawl_report.json").exists()
        else {}
    )
    parse = (
        _read_json(paths.processed / "parse_report.json")
        if (paths.processed / "parse_report.json").exists()
        else {}
    )
    stats = {
        "documents": n_docs,
        "chunks": n_chunks,
        "tokens": int(n_tokens),
        "documents_by_type": by_type,
        "chunks_by_type": chunks_by_type,
        "documents_by_year": by_year,
        "documents_by_department": by_dept,
        "documents_by_entity": by_entity,
        "chunk_tokens": {
            "p05": pct[0][0],
            "p25": pct[0][1],
            "median": pct[0][2],
            "p75": pct[0][3],
            "p95": pct[0][4],
            "min": pct[1],
            "max": pct[2],
            "mean": round(float(pct[3] or 0), 1),
        },
        "token_histogram": hist,
        "null_embeddings": null_emb,
        "chars_of_text": int(gaps[7]),
        "coverage_gaps": {
            "documents_with_annex_pdfs_not_ingested": gaps[0],
            "annex_pdfs_not_ingested": int(gaps[1]),
            "documents_with_formula_images": gaps[2],
            "images_not_reproduced": int(gaps[3]),
        },
        "superseded_documents": sum(superseded.values()),
        "superseded_by_source": superseded,
        "chunks_in_superseded_documents": superseded_chunks,
        "pending_supersessions": pending,
        "documents_with_covering_letter": gaps[4],
        "legacy_master_circulars": gaps[5],
        "standalone_circulars": gaps[6],
        "issued_range": {"min": latest[1], "max": latest[0]},
        "last_fetched_at": latest[2],
        "crawl": {
            "listings": crawl.get("listings"),
            "candidates": crawl.get("candidates"),
            "included_by_type": crawl.get("included_by_type"),
            "excluded_by_reason": crawl.get("excluded_by_reason"),
            "fetch_failures": len((crawl.get("details") or {}).get("failures") or {}),
        },
        "parse_status": parse.get("status_counts"),
        "models": {"embedding": get_settings().embedding_model},
        "chunking": {
            "target_tokens": 350,
            "hard_max_tokens": 520,
            "min_tokens": 80,
            "overlap": 0.15,
            "chunker_version": CHUNKER_VERSION,
            "parser_version": PARSER_VERSION,
        },
        "source": "Reserve Bank of India, https://www.rbi.org.in (reproduced without modification)",
    }
    stats = json.loads(
        json.dumps(stats, default=lambda o: o.isoformat() if isinstance(o, date | datetime) else str(o))
    )
    out = paths.processed / "corpus_stats.json"
    if out.exists():
        old = _read_json(out)
        old.pop("generated_at", None)
        if old == stats:
            console.print("stats: unchanged")
            return stats
    _write_json(out, {**stats, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")})
    console.print(f"stats: {n_docs} documents, {n_chunks} chunks, {n_tokens} tokens -> {out}")
    return stats


def gz_size(path: Path) -> int:
    return len(gzip.compress(path.read_bytes()))
