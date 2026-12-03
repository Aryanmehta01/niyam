"""Synthetic seed corpus for the retrieval / generation / API tests.

Creates a throw-away database, applies the real schema, embeds the seed chunks with the real embedding
model and loads them. Nothing here touches the `niyam` database.

Manual use (to run the server against the seed):
    uv run python -m tests.fixtures.seed load niyam_seed_dev
    uv run python -m tests.fixtures.seed drop niyam_seed_dev
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from psycopg import sql

from niyam.config import get_settings

SEED_PATH = Path(__file__).with_name("seed_corpus.json")
# One pair of databases per test process, so two developers, two sessions or parallel CI jobs on the
# same Postgres server cannot drop each other's data. Dropped at exit; leftovers of dead processes
# are swept on the next run.
TEST_PREFIX = "niyam_test_"
TEST_DB = f"niyam_test_rapi_{os.getpid()}"
SCHEMA = Path(__file__).resolve().parents[2] / "niyam" / "db" / "schema.sql"
_ENV_KEYS = (
    "DATABASE_URL",
    "LLM_PROVIDER",
    "LLM_MODEL",
    "DATA_DIR",
    "EVALS_DIR",
    "LEXICAL_BACKEND",
    "ABSTAIN_THRESHOLD",
    "RATE_LIMIT_PER_MINUTE",
    "LLM_RPM",
    "CORS_ORIGINS",
)
_BASE_URL = os.environ.get("NIYAM_TEST_BASE_URL") or get_settings().database_url
_created: set[str] = set()
_tmp_root: tempfile.TemporaryDirectory | None = None


def url_for(dbname: str) -> str:
    parts = urlsplit(_BASE_URL)
    return urlunsplit(parts._replace(path="/" + dbname))


def seed_documents() -> list[dict]:
    return json.loads(SEED_PATH.read_text())["documents"]


def embed_text(doc: dict, chunk: dict) -> str:
    return doc["title"] + "\n" + " > ".join(chunk["heading_path"]) + "\n" + chunk["text"]


def drop_database(dbname: str) -> None:
    if not dbname.startswith(TEST_PREFIX):
        raise ValueError(f"refusing to drop {dbname!r}: test databases start with {TEST_PREFIX!r}")
    with psycopg.connect(url_for("postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(dbname)))
    _created.discard(dbname)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_swept = False


def sweep_stale_databases() -> list[str]:
    """Drop niyam_test_rapi*_<pid> databases whose process is gone (a killed test run)."""
    global _swept
    _swept = True
    dropped: list[str] = []
    with psycopg.connect(url_for("postgres"), autocommit=True) as conn:
        names = [
            r[0]
            for r in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE 'niyam\\_test\\_rapi%'")
        ]
    for name in names:
        pid = name.rsplit("_", 1)[-1]
        if pid.isdigit() and not _pid_alive(int(pid)):
            drop_database(name)
            dropped.append(name)
    return dropped


def load_seed(dbname: str) -> str:
    """(Re)create `dbname` with the schema and the embedded seed corpus. Returns its URL."""
    if not dbname.startswith(TEST_PREFIX):
        raise ValueError(f"test databases must be named {TEST_PREFIX}*: {dbname!r}")
    from pgvector.psycopg import register_vector

    from niyam.retrieval.embedder import get_embedder

    drop_database(dbname)
    with psycopg.connect(url_for("postgres"), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    _created.add(dbname)
    docs = seed_documents()
    texts = [embed_text(d, c) for d in docs for c in d["chunks"]]
    vectors = get_embedder().embed_passages(texts, batch_size=8)
    with psycopg.connect(url_for(dbname), autocommit=True) as conn:
        conn.execute(SCHEMA.read_text())
        register_vector(conn)
        i = 0
        for d in docs:
            body = json.dumps(d["chunks"], sort_keys=True).encode()
            conn.execute(
                "INSERT INTO documents (id, source_type, rbi_id, title, department, reference_no, issued_on, url, "
                "content_hash, n_chunks, meta) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    d["id"],
                    d["source_type"],
                    d["rbi_id"],
                    d["title"],
                    d["department"],
                    d["reference_no"],
                    date.fromisoformat(d["issued_on"]),
                    d["url"],
                    hashlib.sha256(body).hexdigest(),
                    len(d["chunks"]),
                    json.dumps({"synthetic": True, **(d.get("meta") or {})}),
                ),
            )
            offset = 0
            for ordinal, c in enumerate(d["chunks"]):
                conn.execute(
                    "INSERT INTO chunks (document_id, ordinal, heading_path, section_no, text, embed_text, token_count, "
                    "char_start, char_end, embedding) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        d["id"],
                        ordinal,
                        c["heading_path"],
                        c["section_no"],
                        c["text"],
                        texts[i],
                        len(c["text"].split()),
                        offset,
                        offset + len(c["text"]),
                        vectors[i],
                    ),
                )
                offset += len(c["text"]) + 1
                i += 1
        conn.execute("ANALYZE")
    return url_for(dbname)


def _cleanup() -> None:
    for name in list(_created):
        with contextlib.suppress(Exception):  # best effort at interpreter exit
            drop_database(name)


atexit.register(_cleanup)


def ensure_seed_db() -> str:
    """Create and load the test database once per test process."""
    if not _swept:
        sweep_stale_databases()
    if TEST_DB not in _created:
        load_seed(TEST_DB)
    return url_for(TEST_DB)


EMPTY_DB = f"niyam_test_rapi_empty_{os.getpid()}"


def ensure_empty_db() -> str:
    """A database with the schema and no rows (what CI boots the image against)."""
    if not _swept:
        sweep_stale_databases()
    if EMPTY_DB not in _created:
        drop_database(EMPTY_DB)
        with psycopg.connect(url_for("postgres"), autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(EMPTY_DB)))
        _created.add(EMPTY_DB)
        with psycopg.connect(url_for(EMPTY_DB), autocommit=True) as conn:
            conn.execute(SCHEMA.read_text())
    return url_for(EMPTY_DB)


@pytest.fixture(scope="module")
def seed_env() -> Iterator[dict[str, Path]]:
    """Point settings at the seeded test database, the fake LLM and temp data/evals dirs for one module."""
    yield from _env(ensure_seed_db)


@pytest.fixture(scope="module")
def empty_env() -> Iterator[dict[str, Path]]:
    """Same, on a database that has the schema but no corpus."""
    yield from _env(ensure_empty_db)


def _env(make_db) -> Iterator[dict[str, Path]]:
    global _tmp_root
    try:
        database_url = make_db()
    except psycopg.OperationalError as exc:  # pragma: no cover - no local Postgres
        pytest.skip(f"Postgres not available: {exc}")
    if _tmp_root is None:
        _tmp_root = tempfile.TemporaryDirectory(prefix="niyam-test-")
    root = Path(_tmp_root.name)
    data_dir, evals_dir = root / "data", root / "evals"
    (data_dir / "processed").mkdir(parents=True, exist_ok=True)
    (evals_dir / "runs").mkdir(parents=True, exist_ok=True)
    saved = {k: os.environ.get(k) for k in _ENV_KEYS}
    os.environ.update(
        DATABASE_URL=database_url,
        LLM_PROVIDER="fake",
        LLM_MODEL="",
        DATA_DIR=str(data_dir),
        EVALS_DIR=str(evals_dir),
        LEXICAL_BACKEND="bm25s",
        ABSTAIN_THRESHOLD="-3",
        RATE_LIMIT_PER_MINUTE="1000",
        LLM_RPM="6000",
        CORS_ORIGINS="http://localhost:3000",
    )
    # the fastembed model cache must stay where it already is, not move into the temp data dir
    os.environ.setdefault("FASTEMBED_CACHE_PATH", str(get_settings().cache_dir / "fastembed"))
    get_settings.cache_clear()
    yield {"data_dir": data_dir, "evals_dir": evals_dir}
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


@pytest.fixture
async def seeded(seed_env) -> Iterator[dict[str, Path]]:  # noqa: ARG001
    """An open DB pool on the seeded database with retrieval initialised; closed after the test."""
    from niyam.db import close_pool, open_pool
    from niyam.retrieval.pipeline import init_retrieval

    await open_pool(min_size=1, max_size=4)
    await init_retrieval(warm=False)
    yield seed_env
    await close_pool()


if __name__ == "__main__":
    action, name = sys.argv[1], sys.argv[2]
    if action == "load":
        print(load_seed(name))
        _created.discard(name)  # keep it after exit
    elif action == "drop":
        drop_database(name)
    else:
        raise SystemExit("usage: python -m tests.fixtures.seed <load|drop> <dbname>")
