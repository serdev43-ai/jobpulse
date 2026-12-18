"""Shared pytest fixtures.

Integration tests talk to a real Postgres (DATABASE_URL). If it is unreachable they are
skipped locally, but in CI the env var CI=true turns a skip into a failure so a broken service
container is never silently green.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import DictRow, dict_row

from jobpulse.config import get_settings


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get("DATABASE_URL", get_settings().database_url)


@pytest.fixture
def db(database_url: str) -> Iterator[psycopg.Connection[DictRow]]:
    try:
        conn = psycopg.connect(database_url, row_factory=dict_row, connect_timeout=3)
    except psycopg.OperationalError as exc:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Postgres not reachable: {exc}")
    with conn:
        yield conn
