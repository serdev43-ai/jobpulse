"""Publish a public-safe copy of the database to the demo Postgres (Neon free plan).

    DEMO_DATABASE_URL=postgresql://... uv run python -m jobpulse.serving.demo_publish
    # or: make demo-publish

What goes out (docs/sources.md):
- analytics: every dbt table (marts, fct_vacancy, dim_skill, seeds). Views are skipped: they
  read core tables that are not published.
- core.vacancies with `description_clean` cut to a 300-character snippet.
- core.chunks with `text` cut to 300 characters; vectors are kept (derived data, not text), so
  vector search works as locally; keyword search sees only the snippet.
- Nothing from raw_*, core.extractions, core.llm_calls or the embedding cache.

The target gets the same migrations as a local database (including the read-only
`jobpulse_api` role when API_DB_PASSWORD is set), then each published table is replaced in one
transaction, so a failed publish leaves the previous snapshot in place.
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql

from jobpulse.config import get_settings
from jobpulse.logging import configure_logging, get_logger
from jobpulse.migrate import migrate

log = get_logger(__name__)

SNIPPET = 300
CORE_SELECTS: dict[str, str] = {
    "vacancies": "SELECT {cols} FROM core.vacancies WHERE archived_at IS NULL",
    "chunks": "SELECT {cols} FROM core.chunks c WHERE EXISTS (SELECT 1 FROM core.vacancies v "
    "WHERE v.vacancy_id = c.vacancy_id AND v.archived_at IS NULL)",
}
TRUNCATED = {("vacancies", "description_clean"), ("chunks", "text")}


@dataclass(frozen=True)
class PublishStats:
    tables: int
    rows: int


def _columns(conn: psycopg.Connection[Any], schema: str, table: str) -> list[tuple[str, str]]:
    """Insertable columns (generated ones excluded) with their SQL types."""
    return [
        (r[0], r[1])
        for r in conn.execute(
            """SELECT a.attname, format_type(a.atttypid, a.atttypmod)
               FROM pg_attribute a
               WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped
                 AND a.attgenerated = ''
               ORDER BY a.attnum""",
            (f"{schema}.{table}",),
        ).fetchall()
    ]


def _copy(
    src: psycopg.Connection[Any],
    dst: psycopg.Connection[Any],
    schema: str,
    table: str,
    select: str,
    exprs: dict[str, str],
) -> int:
    cols = _columns(src, schema, table)
    names = [c for c, _ in cols]
    select_list = ", ".join(exprs.get(c, f'"{c}"') + f' AS "{c}"' for c in names)
    query = select.format(cols=select_list)
    target = sql.SQL("COPY {}.{} ({}) FROM STDIN").format(
        sql.Identifier(schema),
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, names)),
    )
    n = 0
    with (
        src.cursor().copy(f"COPY ({query}) TO STDOUT".encode()) as out,
        dst.cursor().copy(target) as inp,
    ):
        for block in out:
            inp.write(block)
    row = dst.execute(
        sql.SQL("SELECT count(*) FROM {}.{}").format(sql.Identifier(schema), sql.Identifier(table))
    ).fetchone()
    n = int(row[0]) if row else 0
    return n


def publish(source_url: str, target_url: str) -> PublishStats:
    if source_url == target_url:
        raise ValueError("demo target must not be the source database")
    with psycopg.connect(target_url, autocommit=True) as dst:
        for ext in ("vector", "unaccent", "pg_trgm"):
            dst.execute(sql.SQL("CREATE EXTENSION IF NOT EXISTS {}").format(sql.Identifier(ext)))
        dst.execute("CREATE SCHEMA IF NOT EXISTS analytics")
    migrate(target_url)

    tables = rows = 0
    with psycopg.connect(source_url) as src, psycopg.connect(target_url) as dst:
        analytics = [
            r[0]
            for r in src.execute(
                """SELECT table_name FROM information_schema.tables
                   WHERE table_schema = 'analytics' AND table_type = 'BASE TABLE'
                   ORDER BY table_name"""
            ).fetchall()
        ]
        # One transaction: readers see the old snapshot until commit.
        dst.execute("TRUNCATE core.chunks, core.vacancies CASCADE")
        for table in ("vacancies", "chunks"):
            exprs = {col: f'left("{col}", {SNIPPET})' for t, col in TRUNCATED if t == table}
            n = _copy(src, dst, "core", table, CORE_SELECTS[table], exprs)
            log.info("demo_table_published", table=f"core.{table}", rows=n)
            tables, rows = tables + 1, rows + n
        for table in analytics:
            ident = sql.Identifier("analytics", table)
            dst.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(ident))
            ddl = sql.SQL(", ").join(
                sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL(t))
                for c, t in _columns(src, "analytics", table)
            )
            dst.execute(sql.SQL("CREATE TABLE {} ({})").format(ident, ddl))
            select = f'SELECT {{cols}} FROM analytics."{table}"'  # noqa: S608 - name from pg catalog
            n = _copy(src, dst, "analytics", table, select, {})
            log.info("demo_table_published", table=f"analytics.{table}", rows=n)
            tables, rows = tables + 1, rows + n
        dst.execute("GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO jobpulse_reader")
        longest = dst.execute(
            "SELECT greatest((SELECT max(length(description_clean)) FROM core.vacancies),"
            " (SELECT max(length(text)) FROM core.chunks))"
        ).fetchone()
        if longest and longest[0] is not None and longest[0] > SNIPPET:
            raise RuntimeError(f"published text longer than {SNIPPET} characters; aborting")
        dst.commit()
    stats = PublishStats(tables=tables, rows=rows)
    log.info("demo_published", **stats.__dict__)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--target", default=os.environ.get("DEMO_DATABASE_URL"))
    args = parser.parse_args()
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    if not args.target:
        raise SystemExit("set DEMO_DATABASE_URL (e.g. `terraform output -raw neon_connection_uri`)")
    publish(s.database_url, args.target)


if __name__ == "__main__":
    main()
