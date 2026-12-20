"""`make demo` loader: fixture into an empty database, refuses to overwrite real data."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.demo import DemoRefusedError, load_demo
from tests.conftest import reset_database

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def test_demo_loads_fixture_and_guards_existing_data(
    test_database_url: str, tmp_path: Path
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url,
        llm_provider="rules",
        log_json=False,
        dlt_pipelines_dir=str(tmp_path / "dlt"),
    )
    reset_database(test_database_url)
    stats = load_demo(settings)
    assert stats.vacancies == 60
    assert stats.extracted == 60
    assert stats.chunks >= 60
    with psycopg.connect(test_database_url) as conn:
        row = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE embedding IS NOT NULL) FROM core.chunks"
        ).fetchone()
    assert row is not None
    assert row[0] == row[1] == stats.chunks
    with pytest.raises(DemoRefusedError, match="already has 60 rows"):
        load_demo(settings)
    assert load_demo(settings, force=True).vacancies == 60  # rerun with force is idempotent
