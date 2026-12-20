"""Shared pytest fixtures.

Integration tests talk to a real Postgres. Read-only bootstrap tests use DATABASE_URL as is;
tests that write data use a separate database `<name>_test` on the same server (created on
demand, extensions + migrations applied), so a local test run never touches dev data.
If Postgres is unreachable the tests are skipped locally; in CI (CI=true) that is a failure.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from jobpulse.config import Settings, get_settings
from jobpulse.migrate import migrate

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def _skip_or_fail(exc: Exception) -> None:
    if os.environ.get("CI"):
        raise exc
    pytest.skip(f"Postgres not reachable: {exc}")


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get("DATABASE_URL", get_settings().database_url)


@pytest.fixture
def db(database_url: str) -> Iterator[psycopg.Connection[DictRow]]:
    try:
        conn = psycopg.connect(database_url, row_factory=dict_row, connect_timeout=3)
    except psycopg.OperationalError as exc:
        _skip_or_fail(exc)
        raise
    with conn:
        yield conn


@pytest.fixture(scope="session")
def test_database_url(database_url: str) -> str:
    """URL of a throw-away database with extensions, schemas and migrations applied."""
    parts = urlsplit(database_url)
    test_name = f"{parts.path.strip('/') or 'jobpulse'}_test"
    try:
        with psycopg.connect(database_url, autocommit=True, connect_timeout=3) as admin:
            exists = admin.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (test_name,)
            ).fetchone()
            if not exists:
                admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_name)))
    except psycopg.OperationalError as exc:
        _skip_or_fail(exc)
        raise
    # dlt wants a URL (not key=value conninfo), so swap the path component.
    url = parts._replace(path=f"/{test_name}").geturl()
    with psycopg.connect(url, autocommit=True) as conn:
        for f in sorted((ROOT / "docker" / "postgres" / "init").glob("*.sql")):
            conn.execute(f.read_text().encode())
    migrate(url)
    return url


def reset_database(url: str) -> None:
    """Drop every dlt dataset and empty core tables (keeps migrations)."""
    with psycopg.connect(url, autocommit=True) as conn:
        schemas = [
            r[0]
            for r in conn.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'raw\\_%'"
            ).fetchall()
        ]
        for s in schemas:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(s)))
        tables = [
            r[0]
            for r in conn.execute(
                """SELECT tablename FROM pg_tables
                   WHERE schemaname = 'core' AND tablename <> 'schema_migrations'"""
            ).fetchall()
        ]
        if tables:
            conn.execute(
                sql.SQL("TRUNCATE {} CASCADE").format(
                    sql.SQL(", ").join(sql.Identifier("core", t) for t in tables)
                )
            )


@pytest.fixture
def clean_db(test_database_url: str) -> str:
    reset_database(test_database_url)
    return test_database_url


@pytest.fixture
def test_settings(tmp_path: Path, test_database_url: str) -> Settings:
    """Fast, offline settings: no rate-limit waits, no HTTP cache, wide lookback."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url,
        rate_limit_rps=1000,
        http_cache_dir=None,
        http_max_attempts=3,
        http_backoff_s=0.01,
        ingest_lookback_days=3650,
        dlt_pipelines_dir=str(tmp_path / "dlt"),
        llm_provider="fake",
        log_json=False,
    )
