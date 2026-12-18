"""dbt build (seeds, models, contracts, tests) on the offline fixture data — what CI runs."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest
from dbt.cli.main import dbtRunner

from jobpulse.config import Settings
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.rules import RulesProvider
from jobpulse.extraction.taxonomy import load_taxonomy
from tests.conftest import ROOT
from tests.integration.test_ingestion import _ingest_all

pytestmark = [pytest.mark.integration, pytest.mark.slow]

DBT_DIR = ROOT / "dbt" / "jobpulse"


def _scalar(url: str, query: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(query.encode()).fetchone()
    assert row is not None
    return int(row[0])


def test_dbt_build_on_fixtures(
    clean_db: str, test_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ingest_all(test_settings)
    taxonomy = load_taxonomy(
        str(ROOT / test_settings.taxonomy_path), test_settings.taxonomy_fuzzy_threshold
    )
    stats = asyncio.run(run_extraction(settings=test_settings, provider=RulesProvider(taxonomy)))
    assert stats.failed == 0

    url = urlsplit(clean_db)
    for key, value in {
        "DBT_PG_HOST": url.hostname or "localhost",
        "POSTGRES_PORT": str(url.port or 5432),
        "POSTGRES_USER": url.username or "jobpulse",
        "POSTGRES_PASSWORD": url.password or "",
        "POSTGRES_DB": url.path.strip("/"),
    }.items():
        monkeypatch.setenv(key, value)

    args = ["--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR),
            "--target-path", str(tmp_path / "target"), "--log-path", str(tmp_path / "logs")]  # fmt: skip
    result = dbtRunner().invoke(["build", "--quiet", *args])
    assert result.success, result.exception

    canonical = _scalar(clean_db, "SELECT count(*) FROM core.vacancies WHERE is_canonical")
    assert _scalar(clean_db, "SELECT count(*) FROM analytics.fct_vacancy") == canonical
    assert (
        _scalar(clean_db, "SELECT count(*) FROM analytics.fct_vacancy WHERE has_extraction")
        == canonical
    )
    assert _scalar(clean_db, "SELECT count(*) FROM analytics.mart_skill_demand_weekly") > 0
    # rebuild is idempotent
    assert dbtRunner().invoke(["build", "--quiet", *args]).success
    assert _scalar(clean_db, "SELECT count(*) FROM analytics.fct_vacancy") == canonical
