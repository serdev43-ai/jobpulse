"""Thin Postgres helpers (psycopg 3).

We use plain SQL rather than an ORM: the warehouse is SQL-first (dbt, pgvector, full-text),
and explicit SQL is easier to explain and to EXPLAIN.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import DictRow, dict_row

from jobpulse.config import get_settings


@contextmanager
def connect(
    database_url: str | None = None, *, autocommit: bool = False
) -> Iterator[psycopg.Connection[DictRow]]:
    """Open a connection that returns rows as dicts; commits on success, rolls back on error."""
    url = database_url or get_settings().database_url
    with psycopg.connect(url, row_factory=dict_row, autocommit=autocommit) as conn:
        yield conn
