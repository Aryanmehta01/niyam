"""Apply schema.sql. Usage: uv run python -m niyam.db.migrate"""

from __future__ import annotations

from pathlib import Path

import psycopg

from niyam.config import get_settings


def migrate() -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        conn.execute(sql)
    print("schema applied")


if __name__ == "__main__":
    migrate()
