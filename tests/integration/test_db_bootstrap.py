import psycopg
import pytest
from psycopg.rows import DictRow

pytestmark = pytest.mark.integration


def test_extensions_installed(db: psycopg.Connection[DictRow]) -> None:
    rows = db.execute("select extname from pg_extension").fetchall()
    names = {r["extname"] for r in rows}
    assert {"vector", "unaccent", "pg_trgm"} <= names


def test_schemas_exist(db: psycopg.Connection[DictRow]) -> None:
    rows = db.execute("select schema_name from information_schema.schemata").fetchall()
    names = {r["schema_name"] for r in rows}
    assert {"raw", "core", "analytics", "dagster"} <= names


def test_vector_roundtrip(db: psycopg.Connection[DictRow]) -> None:
    row = db.execute("select '[1,0,0]'::vector <=> '[0,1,0]'::vector as d").fetchone()
    assert row is not None
    assert row["d"] == pytest.approx(1.0)
