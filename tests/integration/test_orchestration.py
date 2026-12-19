"""Asset checks with crafted bad data, sensors, and an in-process partitioned run on fixtures."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import dagster as dg
import psycopg
import pytest
import respx
from dagster_dlt import DagsterDltResource

from jobpulse.config import Settings
from jobpulse.orchestration import checks, resources
from jobpulse.orchestration.assets import INGESTION_ASSETS, core_vacancies, vacancy_extractions
from jobpulse.orchestration.resources import LLMResource, PostgresResource
from tests.integration.test_ingestion import _mock_sources
from tests.unit.test_orchestration_defs import defs  # noqa: F401  (module fixture)

pytestmark = pytest.mark.integration

DAY = datetime(2026, 12, 10, tzinfo=UTC)


def _vacancy(
    conn: psycopg.Connection[Any], vid: str, published: datetime, text: str = "ok"
) -> None:
    conn.execute(
        """INSERT INTO core.vacancies (vacancy_id, source, source_item_id, source_url, title,
               region, published_at, first_seen_at, last_seen_at, description_clean,
               text_completeness, lang, content_hash, dedup_key)
           VALUES (%s, 'dou', %s, 'https://example.org', 'Data Engineer', 'UA', %s, %s, %s, %s,
                   'full', 'en', %s, %s)""",
        (vid, vid, published, published, published, text, f"h-{vid}", f"k {vid}"),
    )


@pytest.fixture
def conn(clean_db: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(clean_db, autocommit=True) as c:
        yield c


def test_pii_check_flags_leaked_contacts(conn: psycopg.Connection[Any]) -> None:
    _vacancy(conn, "clean", DAY)
    assert checks.pii_in_window(conn, DAY, DAY + timedelta(days=1)).passed
    _vacancy(conn, "leak", DAY, "Send your CV to anna.bondar@example.com or +380 67 123 45 67")
    outcome = checks.pii_in_window(conn, DAY, DAY + timedelta(days=1))
    assert not outcome.passed
    assert outcome.metadata["rows_with_pii"] == 1
    assert outcome.metadata["example_vacancy_ids"] == "leak"


def test_empty_window_fails_nonempty_check(conn: psycopg.Connection[Any]) -> None:
    assert not checks.sources_nonempty(conn, DAY, DAY + timedelta(days=1)).passed
    _vacancy(conn, "a", DAY)
    ok = checks.sources_nonempty(conn, DAY, DAY + timedelta(days=1))
    assert ok.passed
    assert ok.metadata == {"rows_dou": 1}


def test_volume_anomaly(conn: psycopg.Connection[Any]) -> None:
    window = (DAY, DAY + timedelta(days=1))
    assert checks.volume_anomaly(conn, *window).passed  # no history → pass, says so
    for d in range(1, 15):
        for i in range(10 + d % 3):  # 10-12 per day
            _vacancy(conn, f"h{d}-{i}", DAY - timedelta(days=d, hours=-1))
    for i in range(11):
        _vacancy(conn, f"n{i}", DAY + timedelta(hours=2))
    assert checks.volume_anomaly(conn, *window).passed
    for i in range(60):
        _vacancy(conn, f"spike{i}", DAY + timedelta(hours=3))
    spike = checks.volume_anomaly(conn, *window)
    assert not spike.passed
    assert float(spike.metadata["z_score"]) > 3


def test_extraction_quality(conn: psycopg.Connection[Any]) -> None:
    for i in range(5):
        _vacancy(conn, f"v{i}", DAY)
        status = "invalid" if i < 2 else "ok"
        conn.execute(
            """INSERT INTO core.extractions (vacancy_id, content_hash, prompt_version, model_id,
                   provider, payload, status, attempts)
               VALUES (%s, %s, 'p@1', 'm', 'fake', %s, %s, 1)""",
            (f"v{i}", f"h-v{i}", None if status == "invalid" else '{"skills": []}', status),
        )
    conn.execute(
        """INSERT INTO core.extraction_skills (vacancy_id, content_hash, prompt_version, model_id,
               raw_skill, skill_id, match_method, match_score)
           VALUES ('v2', 'h-v2', 'p@1', 'm', 'Python', 'python', 'exact', 100),
                  ('v2', 'h-v2', 'p@1', 'm', 'Foo', NULL, 'unmapped', 0)"""
    )
    fail, unmapped, versions = checks.extraction_quality(
        conn, DAY, DAY + timedelta(days=1), "p@1", "m"
    )
    assert not fail.passed
    assert fail.metadata["failure_rate"] == 0.4
    assert not unmapped.passed
    assert unmapped.metadata["unmapped_rate"] == 0.5
    assert versions.passed


def _resources(url: str) -> dict[str, Any]:
    return {
        "postgres": PostgresResource(database_url=url),
        "llm": LLMResource(provider="rules", model="rules-baseline"),
        "dlt": DagsterDltResource(),
    }


def test_prompt_sensor_alerts_by_default(
    defs: dg.Definitions,  # noqa: F811
    conn: psycopg.Connection[Any],
    clean_db: str,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resources, "get_settings", lambda: test_settings)
    sensor = defs.resolve_sensor_def("prompt_version_sensor")
    _vacancy(conn, "v", DAY)
    conn.execute(
        """INSERT INTO core.extractions (vacancy_id, content_hash, prompt_version, model_id,
               provider, payload, status, attempts)
           VALUES ('v', 'h-v', 'rules_v0', 'rules-baseline', 'rules', '{}', 'ok', 1)"""
    )
    ctx = dg.build_sensor_context(resources=_resources(clean_db))
    result = sensor.evaluate_tick(ctx)
    assert not result.run_requests
    assert "rules_v0 → rules_v1" in (result.skip_message or "")
    assert result.cursor == "rules_v1"


def test_unmapped_sensor_requests_review_run(
    defs: dg.Definitions,  # noqa: F811
    conn: psycopg.Connection[Any],
    clean_db: str,
) -> None:
    sensor = defs.resolve_sensor_def("unmapped_skills_sensor")
    ctx = dg.build_sensor_context(resources=_resources(clean_db))
    assert not sensor.evaluate_tick(ctx).run_requests
    for i in range(25):
        conn.execute(
            """INSERT INTO core.skill_unmapped (raw_skill_key, example, n_vacancies,
                   first_seen, last_seen) VALUES (%s, %s, 1, now(), now())""",
            (f"tool{i}", f"Tool {i}"),
        )
    result = sensor.evaluate_tick(dg.build_sensor_context(resources=_resources(clean_db)))
    assert [r.tags["needs-taxonomy-review"] for r in result.run_requests] == ["true"]
    again = sensor.evaluate_tick(
        dg.build_sensor_context(resources=_resources(clean_db), cursor=result.cursor)
    )
    assert not again.run_requests


def test_partition_range_run_end_to_end_and_rerun_is_idempotent(
    clean_db: str,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resources, "get_settings", lambda: test_settings)
    assets = [*INGESTION_ASSETS, core_vacancies, vacancy_extractions]
    tags = {
        "dagster/asset_partition_range_start": "2026-11-19",
        "dagster/asset_partition_range_end": "2026-12-18",
    }

    def run() -> dg.ExecuteInProcessResult:
        with respx.mock(assert_all_called=False) as router:
            _mock_sources(router)
            return dg.materialize(assets, resources=_resources(clean_db), tags=tags)

    first = run()
    assert first.success
    evaluations = first.get_asset_check_evaluations()
    assert evaluations
    assert all(e.passed for e in evaluations), [e.check_name for e in evaluations if not e.passed]

    def counts() -> tuple[int, int]:
        with psycopg.connect(clean_db) as c:
            row = c.execute(
                "SELECT (SELECT count(*) FROM core.vacancies), (SELECT count(*) FROM core.extractions)"
            ).fetchone()
        assert row is not None
        return int(row[0]), int(row[1])

    before = counts()
    assert before[0] > 0
    assert run().success
    assert counts() == before
