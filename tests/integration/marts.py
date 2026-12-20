"""Build the dbt marts on the test database (shared by API / MCP tests)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

from dbt.cli.main import dbtRunner

from jobpulse.config import Settings
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.rules import RulesProvider
from jobpulse.extraction.taxonomy import load_taxonomy
from tests.conftest import ROOT
from tests.integration.test_ingestion import _ingest_all

DBT_DIR = ROOT / "dbt" / "jobpulse"


def build_fixture_marts(settings: Settings, work_dir: Path) -> None:
    """Fixture sources → core → rules extraction → dbt build (seeds, models, tests)."""
    _ingest_all(settings)
    taxonomy = load_taxonomy(str(ROOT / settings.taxonomy_path), settings.taxonomy_fuzzy_threshold)
    asyncio.run(run_extraction(settings=settings, provider=RulesProvider(taxonomy)))
    url = urlsplit(settings.database_url)
    env = {
        "DBT_PG_HOST": url.hostname or "localhost",
        "POSTGRES_PORT": str(url.port or 5432),
        "POSTGRES_USER": url.username or "jobpulse",
        "POSTGRES_PASSWORD": url.password or "",
        "POSTGRES_DB": url.path.strip("/"),
    }
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        args = ["--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR),
                "--target-path", str(work_dir / "target"), "--log-path", str(work_dir / "logs")]  # fmt: skip
        result = dbtRunner().invoke(["build", "--quiet", "--exclude", "test_type:data", *args])
        if not result.success:
            raise RuntimeError(f"dbt build failed: {result.exception}")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
