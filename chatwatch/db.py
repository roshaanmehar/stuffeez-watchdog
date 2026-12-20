"""Connections and the migration runner.

On Vercel every request opens its own connection to Supabase's *transaction*
pooler (port 6543). That pooler hands the connection to another client after
each transaction, so server-side prepared statements must be off
(``prepare_threshold=None``) or a later statement finds somebody else's.
Migrations need a real session and use DIRECT_URL (session pooler, 5432).
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg.rows import dict_row

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

# Any constant works; it only has to be the same in every process.
_MIGRATION_LOCK = 4_217_001

# Query parameters other tools put in Supabase URLs that libpq refuses.
_FOREIGN_PARAMS = {"pgbouncer", "connection_limit", "pool_timeout", "schema"}


def clean_url(url: str) -> str:
    """Strip quotes and the Prisma-only parameters (``?pgbouncer=true``)."""
    url = url.strip().strip('"').strip("'")
    parts = urlsplit(url)
    if not parts.query:
        return url
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in _FOREIGN_PARAMS]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(
        clean_url(url),
        row_factory=dict_row,
        autocommit=True,
        prepare_threshold=None,
        connect_timeout=10,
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
