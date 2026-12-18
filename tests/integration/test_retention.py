from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from jobpulse.clean.build_core import build_core
from jobpulse.clean.retention import run_retention
from jobpulse.config import Settings
from tests.integration.test_ingestion import _ingest_all

pytestmark = pytest.mark.integration


def test_retention_purges_old_raw_text_and_archives(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    old = datetime.now(UTC) - timedelta(days=400)
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE raw_dou.jobs SET published_at = %s", (old,))
        conn.execute("UPDATE core.vacancies SET last_seen_at = %s WHERE source = 'dou'", (old,))
        n_dou = conn.execute("SELECT count(*) FROM raw_dou.jobs").fetchone()
    assert n_dou is not None

    dry = run_retention(clean_db, dry_run=True)
    assert dry.raw_descriptions_purged == n_dou[0]
    with psycopg.connect(clean_db) as conn:
        left = conn.execute(
            "SELECT count(*) FROM raw_dou.jobs WHERE description_raw IS NULL"
        ).fetchone()
    assert left == (0,)

    stats = run_retention(clean_db)
    assert stats.raw_descriptions_purged == n_dou[0]
    assert stats.vacancies_archived == n_dou[0]
    # idempotent: nothing left to do
    assert run_retention(clean_db) == type(stats)(0, 0)
    # core rebuild keeps working with purged raw text (empty description)
    build_core(clean_db)
