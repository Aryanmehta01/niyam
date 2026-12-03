"""`uv run python -m niyam.ingest <crawl|parse|chunk|embed|load|index|stats|all> [--limit N]`"""

from __future__ import annotations

import time
from typing import Annotated

import typer

from .http import WafBlocked
from .pipeline import (
    Paths,
    console,
    record_timing,
    stage_chunk,
    stage_crawl,
    stage_embed,
    stage_index,
    stage_load,
    stage_parse,
    stage_stats,
    stage_versions,
)

app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="Niyam ingestion pipeline (RBI regulations)."
)

Limit = Annotated[
    int | None, typer.Option("--limit", help="Process only N documents (stratified across types).")
]


def _timed(paths: Paths, name: str, fn, *args, **kwargs):
    t = time.monotonic()
    out = fn(*args, **kwargs)
    secs = time.monotonic() - t
    record_timing(paths, name, secs, {"limit": kwargs.get("limit")} if "limit" in kwargs else None)
    console.print(f"[green]{name} done in {secs:.1f}s")
    return out


@app.command()
def crawl(
    limit: Limit = None,
    include_amendments: Annotated[
        bool, typer.Option(help="Keep 'Amendment' directions from the notification years.")
    ] = False,
    include_notices: Annotated[bool, typer.Option(help="Keep auction / UNSC / UAPA notices.")] = False,
    refresh_listings: Annotated[
        bool, typer.Option(help="Re-fetch listing pages instead of using the cache.")
    ] = False,
    since: Annotated[int, typer.Option(help="First notification year to enumerate.")] = 2023,
    enumerate_only: Annotated[
        bool, typer.Option(help="Build the catalog without fetching detail pages.")
    ] = False,
) -> None:
    """Enumerate listings and fetch detail pages (<= 1 req/s, cached, resumable)."""
    paths = Paths()
    try:
        _timed(
            paths,
            "crawl",
            stage_crawl,
            paths,
            limit=limit,
            include_amendments=include_amendments,
            include_notices=include_notices,
            refresh_listings=refresh_listings,
            since=since,
            enumerate_only=enumerate_only,
        )
    except WafBlocked as exc:
        console.print(
            f"[red bold]{exc}. Stopping now. Wait (tens of minutes) before re-running; the cache resumes the crawl."
        )
        raise typer.Exit(3) from exc


@app.command()
def parse(limit: Limit = None, force: bool = False) -> None:
    """Parse cached HTML into data/processed/docs/*.json."""
    paths = Paths()
    _timed(paths, "parse", stage_parse, paths, limit=limit, force=force)


@app.command()
def chunk(limit: Limit = None, force: bool = False) -> None:
    """Heading-aware chunking into data/processed/chunks/*.json."""
    paths = Paths()
    _timed(paths, "chunk", stage_chunk, paths, limit=limit, force=force)


@app.command()
def embed(limit: Limit = None, batch_size: int = 32) -> None:
    """Embed chunks (fastembed, bge-small-en-v1.5) into data/processed/embeddings/."""
    paths = Paths()
    _timed(paths, "embed", stage_embed, paths, limit=limit, batch_size=batch_size)


@app.command()
def load(
    limit: Limit = None,
    prune: Annotated[bool, typer.Option(help="Delete DB documents no longer in the corpus.")] = False,
) -> None:
    """Upsert documents and chunks into Postgres (skips unchanged documents by content_hash)."""
    paths = Paths()
    _timed(paths, "load", stage_load, paths, limit=limit, prune=prune)


@app.command()
def versions() -> None:
    """Mark superseded documents (documents.meta.superseded_by); metadata only."""
    paths = Paths()
    _timed(paths, "versions", stage_versions, paths)


@app.command()
def index(force: bool = False) -> None:
    """Build the persisted BM25 index (data/index/bm25) if it is stale."""
    paths = Paths()
    _timed(paths, "index", stage_index, force=force)


@app.command()
def stats() -> None:
    """Write data/processed/corpus_stats.json from the database."""
    paths = Paths()
    _timed(paths, "stats", stage_stats, paths)


@app.command("all")
def run_all(
    limit: Limit = None,
    include_amendments: bool = False,
    include_notices: bool = False,
    refresh_listings: bool = False,
    since: int = 2023,
    prune: Annotated[
        bool, typer.Option(help="Delete DB documents no longer in the corpus (only without --limit).")
    ] = False,
) -> None:
    """crawl -> parse -> chunk -> embed -> load -> versions -> index -> stats."""
    crawl(
        limit=limit,
        include_amendments=include_amendments,
        include_notices=include_notices,
        refresh_listings=refresh_listings,
        since=since,
        enumerate_only=False,
    )
    parse(limit=limit, force=False)
    chunk(limit=limit, force=False)
    embed(limit=limit, batch_size=32)
    load(limit=limit, prune=prune)
    versions()
    index(force=False)
    stats()


if __name__ == "__main__":
    app()
