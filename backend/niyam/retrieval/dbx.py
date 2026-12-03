"""Typed access to the shared pool: its connections are configured with `dict_row`, which the pool's
type does not say."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from psycopg import AsyncConnection

from niyam.db import get_pool

Row = dict[str, Any]


@asynccontextmanager
async def connection() -> AsyncIterator[AsyncConnection[Row]]:
    async with get_pool().connection() as conn:
        yield cast("AsyncConnection[Row]", conn)


async def fetch_one(conn: AsyncConnection[Row], sql: str, params: list[Any] | None = None) -> Row:
    """For queries that always return a row (aggregates)."""
    row = await (await conn.execute(sql, params)).fetchone()  # type: ignore[arg-type]
    if row is None:
        raise RuntimeError("query returned no row")
    return row
