"""Demo publish: only public-safe columns and tables reach the target database."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.evaluation.retrieval_eval import ensure_eval_database
from jobpulse.serving.demo_publish import SNIPPET, publish
from tests.conftest import reset_database
from tests.integration.marts import build_fixture_marts

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def test_publish_truncates_text_and_skips_private_tables(
    test_database_url: str, tmp_path: Path
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url, rate_limit_rps=1000, http_cache_dir=None,
        http_backoff_s=0.01, ingest_lookback_days=3650, dlt_pipelines_dir=str(tmp_path / "dlt"),
        llm_provider="rules", embed_provider="hashing", log_json=False,
    )  # fmt: skip
    reset_database(test_database_url)
    build_fixture_marts(settings, tmp_path)
    build_index(settings, embedder=HashingEmbedder(), database_url=test_database_url)
    with psycopg.connect(test_database_url) as conn:  # fixture texts are short: make one long
        conn.execute(
            "UPDATE core.vacancies SET description_clean = repeat('Python dbt ', 100) "
            "WHERE vacancy_id = (SELECT min(vacancy_id) FROM core.vacancies)"
        )
        conn.execute(
            "UPDATE core.chunks SET text = repeat('Airflow ', 100) "
            "WHERE chunk_id = (SELECT min(chunk_id) FROM core.chunks)"
        )
    target = ensure_eval_database(test_database_url, suffix="_demo")

    first = publish(test_database_url, target)
    second = publish(test_database_url, target)  # rerun replaces, never duplicates
    assert first == second

    with psycopg.connect(test_database_url) as src, psycopg.connect(target) as dst:

        def one(conn: psycopg.Connection[object], q: str) -> object:
            row = conn.execute(q.encode()).fetchone()
            return row[0] if row else None

        assert one(src, "SELECT max(length(description_clean)) FROM core.vacancies") > SNIPPET  # type: ignore[operator]
        assert one(dst, "SELECT max(length(description_clean)) FROM core.vacancies") <= SNIPPET  # type: ignore[operator]
        assert one(dst, "SELECT max(length(text)) FROM core.chunks") <= SNIPPET  # type: ignore[operator]
        assert one(dst, "SELECT count(*) FROM core.chunks WHERE embedding IS NULL") == 0
        for private in ("core.extractions", "core.llm_calls", "core.embedding_cache"):
            assert one(dst, f"SELECT count(*) FROM {private}") == 0
        assert one(dst, "SELECT count(*) FROM analytics.mart_skill_demand_weekly") == one(
            src, "SELECT count(*) FROM analytics.mart_skill_demand_weekly"
        )
        assert one(dst, "SELECT to_regclass('analytics.stg_vacancies')") is None  # views not copied
    with pytest.raises(ValueError, match="must not be the source"):
        publish(test_database_url, test_database_url)
