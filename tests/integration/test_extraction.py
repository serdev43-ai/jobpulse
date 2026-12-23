"""Extraction against the test DB with a scripted provider: cache, repair, failure, versions."""

from __future__ import annotations

import asyncio
import json

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.base import LLMError, Message
from jobpulse.extraction.providers.fake import FakeProvider
from tests.integration.test_ingestion import _ingest_all

pytestmark = pytest.mark.integration

GOOD = json.dumps(
    {
        "skills": ["Python", "PySpark", "Weird Tool"],
        "seniority": "senior",
        "remote_policy": "remote",
    }
)


def _good(_: list[Message]) -> str:
    return GOOD


def _count(url: str, sql: str) -> int:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode()).fetchone()
        assert row is not None
        return int(row[0])


def _canonical(url: str) -> int:
    return _count(url, "SELECT count(*) FROM core.vacancies WHERE is_canonical")


def test_second_run_makes_zero_provider_calls(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    n = _canonical(clean_db)
    p1 = FakeProvider(_good)
    s1 = asyncio.run(run_extraction(settings=test_settings, provider=p1))
    assert s1.ok == n
    assert len(p1.calls) == n

    p2 = FakeProvider(_good)
    s2 = asyncio.run(run_extraction(settings=test_settings, provider=p2))
    assert len(p2.calls) == 0
    assert s2.cache_hits == n
    assert _count(clean_db, "SELECT count(*) FROM core.extractions") == n
    assert _count(clean_db, "SELECT count(*) FROM core.llm_calls WHERE cache_hit") == n
    # skills normalised: PySpark → spark, unknown tool recorded for review
    assert (
        _count(clean_db, "SELECT count(*) FROM core.extraction_skills WHERE skill_id = 'spark'")
        == n
    )
    assert (
        _count(
            clean_db,
            "SELECT n_vacancies FROM core.skill_unmapped WHERE raw_skill_key = 'weird tool'",
        )
        == n
    )


def test_repair_turn_fixes_invalid_answer(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)

    def responder(messages: list[Message]) -> str:
        # first attempt: inconsistent salary; repair turn (has assistant msg) → valid
        if any(m["role"] == "assistant" for m in messages):
            return GOOD
        return json.dumps(
            {
                "salary_min": 5000,
                "salary_max": 1000,
                "salary_currency": "USD",
                "salary_period": "month",
            }
        )

    p = FakeProvider(responder)
    s = asyncio.run(run_extraction(settings=test_settings, provider=p, limit=1))
    assert s.ok == 1
    assert len(p.calls) == 2
    repair = p.calls[1][-1]["content"]
    assert "salary_min must be <= salary_max" in repair
    assert _count(clean_db, "SELECT count(*) FROM core.llm_calls WHERE status = 'invalid'") == 1


def test_always_invalid_marks_row_invalid(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    p = FakeProvider(lambda _m: "not json at all")
    s = asyncio.run(run_extraction(settings=test_settings, provider=p, limit=2))
    assert s.invalid == 2
    assert len(p.calls) == 2 * test_settings.llm_max_attempts
    # invalid rows are not retried by default (temperature 0 → same answer)
    p2 = FakeProvider(_good)
    s2 = asyncio.run(run_extraction(settings=test_settings, provider=p2, limit=2))
    assert s2.skipped_invalid == 2


def test_failed_rows_are_retried_next_run(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    n = _canonical(clean_db)
    down = FakeProvider([LLMError("ollama down")] * n)
    s1 = asyncio.run(run_extraction(settings=test_settings, provider=down))
    assert s1.failed == n
    up = FakeProvider(_good)
    s2 = asyncio.run(run_extraction(settings=test_settings, provider=up))
    assert s2.ok == n
    assert len(up.calls) == n
    assert _count(clean_db, "SELECT count(*) FROM core.extractions WHERE status = 'ok'") == n


def test_new_prompt_or_model_writes_new_rows(clean_db: str, test_settings: Settings) -> None:
    _ingest_all(test_settings)
    n = _canonical(clean_db)
    asyncio.run(run_extraction(settings=test_settings, provider=FakeProvider(_good, model_id="m1")))
    asyncio.run(run_extraction(settings=test_settings, provider=FakeProvider(_good, model_id="m2")))
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute(
            "SELECT model_id, count(*) FROM core.extractions GROUP BY 1 ORDER BY 1"
        ).fetchall()
    assert rows == [("m1", n), ("m2", n)]


def test_vacancy_ids_limit_the_run(clean_db: str, test_settings: Settings) -> None:
    """`--labelled` trials must not touch vacancies outside the golden set."""
    _ingest_all(test_settings)
    with psycopg.connect(clean_db) as conn:
        row = conn.execute(
            "SELECT vacancy_id FROM core.vacancies WHERE is_canonical ORDER BY 1 LIMIT 1"
        ).fetchone()
    assert row is not None
    p = FakeProvider(_good)
    stats = asyncio.run(run_extraction(settings=test_settings, provider=p, vacancy_ids=[row[0]]))
    assert (stats.selected, stats.ok, len(p.calls)) == (1, 1, 1)
