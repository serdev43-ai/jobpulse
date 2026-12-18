"""Sources on recorded fixtures → raw_* → core.vacancies; reruns must not duplicate anything."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
import respx
from dlt.common.schema.exceptions import DataValidationError
from dlt.pipeline.exceptions import PipelineStepFailed

from jobpulse.clean.build_core import build_core
from jobpulse.config import Settings
from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.pipeline import SOURCES, run_source
from tests.conftest import FIXTURES

pytestmark = pytest.mark.integration

SRC = FIXTURES / "sources"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}")


def _mock_sources(router: respx.MockRouter, himalayas_body: str | None = None) -> None:
    router.get(url__startswith="https://jobs.dou.ua/vacancies/feeds/").mock(
        return_value=httpx.Response(200, text=(SRC / "dou/feed_data_engineer.xml").read_text())
    )
    router.get(url__startswith="https://djinni.co/jobs/rss/").mock(
        return_value=httpx.Response(200, text=(SRC / "djinni/feed_data_engineer.xml").read_text())
    )
    him = himalayas_body or (SRC / "himalayas/search_page1.json").read_text()
    empty = json.dumps({"jobs": []})

    def himalayas(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page", "1")
        return httpx.Response(200, text=him if page == "1" else empty)

    router.get(url__startswith="https://himalayas.app/jobs/api/search").mock(side_effect=himalayas)
    router.get(url__startswith="https://www.arbeitnow.com/api/job-board-api").mock(
        return_value=httpx.Response(200, text=(SRC / "arbeitnow/page1.json").read_text())
    )
    router.get("https://remoteok.com/api").mock(
        return_value=httpx.Response(200, text=(SRC / "remoteok/api.json").read_text())
    )


def _counts(url: str) -> dict[str, int]:
    with psycopg.connect(url) as conn:
        out = {}
        for source in SOURCES:
            row = conn.execute(f"SELECT count(*) FROM raw_{source}.jobs").fetchone()
            out[source] = row[0] if row else 0
        row = conn.execute(
            "SELECT count(*), count(DISTINCT vacancy_id) FROM core.vacancies"
        ).fetchone()
        assert row is not None
        out["core"], out["core_distinct"] = row
        return out


def _ingest_all(settings: Settings) -> None:
    with respx.mock(assert_all_called=False) as router, PoliteClient(settings) as client:
        _mock_sources(router)
        for source in SOURCES:
            run_source(source, settings=settings, client=client)
    build_core(settings.database_url)


def test_ingest_all_sources_and_rerun_is_idempotent(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    first = _counts(clean_db)
    # Relevance filter: dou 3/3, djinni 3/3, himalayas 1/3 (Poland), arbeitnow 1/3, remoteok 1/3.
    assert first == {
        "dou": 3,
        "djinni": 3,
        "himalayas": 1,
        "arbeitnow": 1,
        "remoteok": 1,
        "core": 9,
        "core_distinct": 9,
    }
    _ingest_all(test_settings)
    assert _counts(clean_db) == first


def test_core_rows_are_clean(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute(
            "SELECT source, region, lang, description_clean, title FROM core.vacancies"
        ).fetchall()
    assert rows
    for source, region, lang, text, title in rows:
        assert not EMAIL_RE.search(text), "email leaked into core"
        assert "<p>" not in text
        assert "<li>" not in text
        assert region == ("UA" if source in ("dou", "djinni") else "EU_REMOTE")
        assert lang in {"uk", "ru", "en", "de", "other"}
        assert title


def test_first_and_last_seen_move_in_the_right_direction(
    clean_db: str, test_settings: Settings
) -> None:
    _ingest_all(test_settings)
    with psycopg.connect(clean_db) as conn:
        before = dict(
            conn.execute("SELECT vacancy_id, first_seen_at FROM core.vacancies").fetchall()
        )
    _ingest_all(test_settings)
    with psycopg.connect(clean_db) as conn:
        after = conn.execute(
            "SELECT vacancy_id, first_seen_at, last_seen_at FROM core.vacancies"
        ).fetchall()
    for vid, first_seen, last_seen in after:
        assert first_seen == before[vid]
        assert last_seen >= first_seen


def test_changed_data_type_violates_contract(clean_db: str, test_settings: Settings) -> None:
    """Upstream sends salary as text: the frozen data-type contract must stop the load."""
    good = (SRC / "himalayas/search_page1.json").read_text()
    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock_sources(router, himalayas_body=good)
        run_source("himalayas", settings=test_settings, client=client)

    drifted = json.loads(good)
    for job in drifted["jobs"]:
        job["minSalary"] = "seventy thousand"
    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock_sources(router, himalayas_body=json.dumps(drifted))
        with pytest.raises(PipelineStepFailed) as excinfo:
            # backfill window so the incremental cursor does not filter the drifted items out
            run_source(
                "himalayas",
                since=datetime(2020, 1, 1, tzinfo=UTC),
                settings=test_settings,
                client=client,
            )
    cause: BaseException | None = excinfo.value
    found = False
    while cause is not None:
        if isinstance(cause, DataValidationError):
            found = True
            break
        cause = cause.__cause__ or cause.__context__
    assert found, f"expected DataValidationError, got {excinfo.value!r}"


def test_retry_after_429_then_success(test_settings: Settings) -> None:
    """429 with Retry-After is retried (after a ~2 s backoff) and then succeeds."""
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, text="ok")

    with respx.mock() as router, PoliteClient(test_settings) as client:
        router.get("https://example.org/feed").mock(side_effect=flaky)
        resp = client.get("https://example.org/feed")
    assert resp.text == "ok"
    assert calls["n"] == 2
