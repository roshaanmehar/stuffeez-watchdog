"""Connections and the migration runner."""

from __future__ import annotations

import logging
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Any constant works; it only has to be the same in every process.
_MIGRATION_LOCK = 4_217_001


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, row_factory=dict_row, autocommit=True)


def make_pool(url: str, max_size: int = 10) -> ConnectionPool:
    return ConnectionPool(
        url,
        min_size=1,
        max_size=max_size,
        kwargs={"row_factory": dict_row, "autocommit": True},
        open=True,
    )


def migrate(url: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply every migrations/NNN_*.sql not yet recorded. Safe to run from several processes."""
    applied: list[str] = []
    with connect(url) as conn:
        conn.execute(
            "create table if not exists schema_migrations ("
            " version text primary key, applied_at timestamptz not null default now())"
        )
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,))
            done = {r["version"] for r in conn.execute("select version from schema_migrations")}
            for path in sorted(directory.glob("*.sql")):
                version = path.stem
                if version in done:
                    continue
                log.info("applying migration %s", version)
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("insert into schema_migrations (version) values (%s)", (version,))
                applied.append(version)
    return applied
