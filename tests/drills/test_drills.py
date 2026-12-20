"""Failure drills: break something realistic, recover, prove the data is consistent afterwards.

Each drill runs against the throw-away test database with recorded source fixtures (no network,
no Ollama) and maps to a section of docs/runbook.md: symptom → detection → impact → fix →
backfill. `make drill-<name>` runs one, `make drills` all of them and writes
evaluation/reports/drills_<date>.json with the observed counts.

Not drilled (optional in the brief): e) Postgres restart during a load.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import dagster as dg
import httpx
import psycopg
import pytest
import respx
from dlt.common.schema.exceptions import DataValidationError
from dlt.pipeline.exceptions import PipelineStepFailed

from jobpulse.clean.build_core import build_core
from jobpulse.clean.retention import run_retention
from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.embeddings.switch import SwitchError, coverage, live_models, prepare, retire, switch
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.base import LLMError, Message
from jobpulse.extraction.providers.fake import FakeProvider
from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.pipeline import SOURCES, abort_pending, run_source
from jobpulse.orchestration import automation, checks, resources
from jobpulse.retrieval.hybrid import search
from tests.integration.test_ingestion import SRC, _ingest_all
from tests.integration.test_orchestration import _resources
from tests.integration.vacancy_seed import seed_vacancies
from tests.unit.test_orchestration_defs import defs  # noqa: F401  (module fixture)

pytestmark = [pytest.mark.integration, pytest.mark.drill]

Handler = Callable[[httpx.Request], httpx.Response]
WIDE = (datetime(2000, 1, 1, tzinfo=UTC), datetime(2100, 1, 1, tzinfo=UTC))
GOOD = json.dumps({"skills": ["Python", "SQL"], "seniority": "senior", "remote_policy": "remote"})


def _fixture(name: str) -> str:
    return (SRC / name).read_text()


def _mock(router: respx.MockRouter, **override: Handler) -> None:
    """All five sources from fixtures; `override` replaces one source's handler."""
    him = _fixture("himalayas/search_page1.json")

    def himalayas(request: httpx.Request) -> httpx.Response:
        body = him if request.url.params.get("page", "1") == "1" else json.dumps({"jobs": []})
        return httpx.Response(200, text=body)

    handlers: dict[str, tuple[str, Handler]] = {
        "dou": (
            "https://jobs.dou.ua/vacancies/feeds/",
            lambda r: httpx.Response(200, text=_fixture("dou/feed_data_engineer.xml")),
        ),
        "djinni": (
            "https://djinni.co/jobs/rss/",
            lambda r: httpx.Response(200, text=_fixture("djinni/feed_data_engineer.xml")),
        ),
        "himalayas": ("https://himalayas.app/jobs/api/search", himalayas),
        "arbeitnow": (
            "https://www.arbeitnow.com/api/job-board-api",
            lambda r: httpx.Response(200, text=_fixture("arbeitnow/page1.json")),
        ),
        "remoteok": (
            "https://remoteok.com/api",
            lambda r: httpx.Response(200, text=_fixture("remoteok/api.json")),
        ),
    }
    for source, (prefix, handler) in handlers.items():
        router.get(url__startswith=prefix).mock(side_effect=override.get(source, handler))


def _raw_counts(url: str) -> dict[str, int]:
    """Rows per raw table (0 when a source never loaded, so its table does not exist yet)."""
    out: dict[str, int] = {}
    with psycopg.connect(url) as conn:
        for source in SOURCES:
            exists = conn.execute("SELECT to_regclass(%s)", (f"raw_{source}.jobs",)).fetchone()
            row = (
                conn.execute(f"SELECT count(*) FROM raw_{source}.jobs".encode()).fetchone()
                if exists and exists[0]
                else (0,)
            )
            out[source] = int(row[0]) if row else 0
        core = conn.execute(
            "SELECT count(*), count(DISTINCT vacancy_id) FROM core.vacancies"
        ).fetchone() or (0, 0)
        out["core"], out["core_distinct"] = int(core[0]), int(core[1])
    return out


def _scalar(url: str, sql: str, params: Any = None) -> Any:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        return row[0] if row else None


def _versions(url: str) -> dict[str, dict[str, int]]:
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            "SELECT prompt_version, status, count(*) FROM core.extractions GROUP BY 1, 2"
        ).fetchall()
    out: dict[str, dict[str, int]] = {}
    for pv, status, n in rows:
        out.setdefault(pv, {})[status] = n
    return out


def _quality(url: str) -> checks.CheckOutcome:
    pv = _scalar(url, "SELECT max(prompt_version) FROM core.extractions")
    with psycopg.connect(url) as conn:
        fail_rate, _, _ = checks.extraction_quality(conn, *WIDE, pv, "fake-model")
    return fail_rate


# --------------------------------------------------------------------------------------------
# a) Source throttles (429) and fails (503)
# --------------------------------------------------------------------------------------------
def test_a_source_429_503(clean_db: str, test_settings: Settings, record: Any) -> None:
    calls = {"himalayas": 0}
    dou_statuses: list[int] = []

    def flaky_dou(request: httpx.Request) -> httpx.Response:
        scripted = {0: httpx.Response(503), 1: httpx.Response(429, headers={"Retry-After": "0"})}
        resp = scripted.get(
            len(dou_statuses), httpx.Response(200, text=_fixture("dou/feed_data_engineer.xml"))
        )
        dou_statuses.append(resp.status_code)
        return resp

    def down(request: httpx.Request) -> httpx.Response:
        calls["himalayas"] += 1
        return httpx.Response(503)

    failed: dict[str, str] = {}
    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock(router, dou=flaky_dou, himalayas=down)
        for source in SOURCES:
            try:
                run_source(source, settings=test_settings, client=client)
            except PipelineStepFailed as exc:
                failed[source] = type(exc.__cause__ or exc).__name__
    build_core(clean_db)
    during = _raw_counts(clean_db)
    assert list(failed) == ["himalayas"]
    assert calls["himalayas"] == test_settings.http_max_attempts  # gave up after the budget
    assert dou_statuses[:3] == [503, 429, 200]  # first DOU feed retried, the rest went through
    assert during["himalayas"] == 0  # a failed extract loads nothing: no partial rows

    # Recovery: the source is back; rerun everything (what the next schedule tick does).
    for _ in range(2):
        _ingest_all(test_settings)
    after = _raw_counts(clean_db)
    assert after["himalayas"] > 0
    assert after["core"] == after["core_distinct"]  # no duplicates after two reruns
    record(
        himalayas_http_calls=calls["himalayas"],
        dou_statuses=dou_statuses,
        failed_sources=failed,
        raw_rows_during_outage=during,
        raw_rows_after_two_reruns=after,
    )


# --------------------------------------------------------------------------------------------
# b) Schema drift: a field changes type upstream
# --------------------------------------------------------------------------------------------
def test_b_schema_drift(clean_db: str, test_settings: Settings, record: Any) -> None:
    good = _fixture("himalayas/search_page1.json")
    drifted = json.loads(good)
    for job in drifted["jobs"]:
        job["minSalary"] = "seventy thousand"  # number → text
    since = datetime(2020, 1, 1, tzinfo=UTC)

    def serve(body: str) -> Handler:
        return lambda r: httpx.Response(
            200, text=body if r.url.params.get("page", "1") == "1" else json.dumps({"jobs": []})
        )

    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock(router, himalayas=serve(good))
        run_source("himalayas", settings=test_settings, client=client)
    before = _scalar(clean_db, "SELECT count(*) FROM raw_himalayas.jobs")

    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock(router, himalayas=serve(json.dumps(drifted)))
        with pytest.raises(PipelineStepFailed) as excinfo:
            run_source("himalayas", since=since, settings=test_settings, client=client)
    chain: list[str] = []
    cause: BaseException | None = excinfo.value
    while cause is not None:
        chain.append(type(cause).__name__)
        cause = cause.__cause__ or cause.__context__
    assert "DataValidationError" in chain, chain
    text_salaries = _scalar(
        clean_db,
        """SELECT count(*) FROM information_schema.columns
           WHERE table_schema = 'raw_himalayas' AND table_name = 'jobs'
             AND column_name LIKE 'salary_min%%' AND data_type = 'text'""",
    )
    assert text_salaries == 0  # the bad type never reached the table
    assert _scalar(clean_db, "SELECT count(*) FROM raw_himalayas.jobs") == before

    # Fix (upstream reverted, or the mapping now coerces the field) → rerun the same window.
    # A plain rerun is not enough: dlt retries the stale failed package and ignores new data.
    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock(router, himalayas=serve(good))
        with pytest.raises(PipelineStepFailed):
            run_source("himalayas", since=since, settings=test_settings, client=client)
    dropped = abort_pending("himalayas", test_settings)
    assert len(dropped) == 1
    with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
        _mock(router, himalayas=serve(good))
        run_source("himalayas", since=since, settings=test_settings, client=client)
    after = _scalar(clean_db, "SELECT count(*) FROM raw_himalayas.jobs")
    assert after == before  # merge on primary key: the rerun window adds no duplicates
    record(
        exception_chain=chain,
        raw_rows_before=before,
        plain_rerun="fails again: dlt retries the pending package",
        aborted_packages=len(dropped),
        raw_rows_after_fix=after,
        contract="columns: freeze, data_type: freeze",
    )
    assert DataValidationError.__name__ in chain


# --------------------------------------------------------------------------------------------
# c) Ollama goes down in the middle of an extraction run
# --------------------------------------------------------------------------------------------
def test_c_llm_down_mid_run(clean_db: str, test_settings: Settings, record: Any) -> None:
    _ingest_all(test_settings)
    canonical = _scalar(clean_db, "SELECT count(*) FROM core.vacancies WHERE is_canonical")
    served = {"n": 0}

    def dies_after_four(_: list[Message]) -> str:
        served["n"] += 1
        if served["n"] > 4:
            raise LLMError("ollama: connection refused")
        return GOOD

    first = asyncio.run(
        run_extraction(settings=test_settings, provider=FakeProvider(dies_after_four))
    )
    assert first.ok == 4
    assert first.failed == canonical - 4
    healthy = FakeProvider(lambda _: GOOD)
    second = asyncio.run(run_extraction(settings=test_settings, provider=healthy))
    assert second.cache_hits == 4  # done work is not redone
    assert len(healthy.calls) == first.failed  # only the failed rows are called again
    assert second.ok == first.failed
    third = asyncio.run(run_extraction(settings=test_settings, provider=healthy))
    assert third.provider_calls == 0
    assert _quality(clean_db).passed
    record(
        canonical_vacancies=canonical,
        run1={"ok": first.ok, "failed": first.failed},
        run2={
            "cache_hits": second.cache_hits,
            "provider_calls": len(healthy.calls),
            "ok": second.ok,
        },
        run3={"provider_calls": third.provider_calls, "cache_hits": third.cache_hits},
        statuses=_versions(clean_db),
    )


# --------------------------------------------------------------------------------------------
# d) LLM returns broken JSON / an impossible salary
# --------------------------------------------------------------------------------------------
def test_d_invalid_llm_output(clean_db: str, test_settings: Settings, record: Any) -> None:
    _ingest_all(test_settings)
    bad: set[str] = set()
    seen: set[str] = set()
    hallucinated = json.dumps(
        {"skills": ["Python"], "salary_min": 9000, "salary_max": 900, "salary_currency": "USD",
         "salary_period": "month"}
    )  # fmt: skip

    def misbehaves(messages: list[Message]) -> str:
        key = next(m["content"] for m in messages if m["role"] == "user")[:300]
        if key not in seen:
            seen.add(key)
            if len(bad) < 3:
                bad.add(key)
        if key not in bad:
            return GOOD
        repairing = any(m["role"] == "assistant" for m in messages)
        return hallucinated if repairing else "Sure! Here is the JSON: {skills: [Python"

    first = asyncio.run(run_extraction(settings=test_settings, provider=FakeProvider(misbehaves)))
    assert first.invalid == 3
    check_failed = _quality(clean_db)
    assert not check_failed.passed  # 3 of 9 invalid > 10% → asset check fails
    salary_in_db = _scalar(
        clean_db,
        "SELECT count(*) FROM core.extractions WHERE (payload->>'salary_min')::int = 9000",
    )
    assert salary_in_db == 0  # the hallucinated salary never lands

    fixed = FakeProvider(lambda _: GOOD)
    skipped = asyncio.run(run_extraction(settings=test_settings, provider=fixed))
    assert skipped.skipped_invalid == 3
    assert not fixed.calls  # invalid rows are not retried silently
    retried = asyncio.run(
        run_extraction(settings=test_settings, provider=fixed, retry_invalid=True)
    )
    assert retried.ok == 3
    check_after = _quality(clean_db)
    assert check_after.passed
    record(
        run1={"ok": first.ok, "invalid": first.invalid, "provider_calls": first.provider_calls},
        check_before=check_failed.metadata,
        run2_skipped_invalid=skipped.skipped_invalid,
        run3_retry_invalid={"ok": retried.ok, "provider_calls": retried.provider_calls},
        check_after=check_after.metadata,
    )


# --------------------------------------------------------------------------------------------
# f) Late-arriving data
# --------------------------------------------------------------------------------------------
def test_f_late_arriving(clean_db: str, test_settings: Settings, record: Any) -> None:
    base = json.loads(_fixture("himalayas/search_page1.json"))
    newest = max(int(j["pubDate"]) for j in base["jobs"])

    def late_copies(days: int, tag: str) -> list[dict[str, Any]]:
        out = []
        for j in base["jobs"]:
            c = dict(j)
            c["guid"] = f"{j['guid']}-{tag}"
            c["pubDate"] = newest - days * 86400
            out.append(c)
        return out

    def serve(jobs: list[dict[str, Any]]) -> Handler:
        body = json.dumps({**base, "jobs": jobs})
        return lambda r: httpx.Response(
            200, text=body if r.url.params.get("page", "1") == "1" else json.dumps({"jobs": []})
        )

    def run(jobs: list[dict[str, Any]], since: datetime | None = None) -> None:
        with respx.mock(assert_all_called=False) as router, PoliteClient(test_settings) as client:
            _mock(router, himalayas=serve(jobs))
            run_source("himalayas", since=since, settings=test_settings, client=client)

    def n(tag: str) -> int:
        return int(
            _scalar(
                clean_db,
                "SELECT count(*) FROM raw_himalayas.jobs WHERE source_item_id LIKE %s",
                (f"%-{tag}",),
            )
        )

    run(base["jobs"])
    day1 = _scalar(clean_db, "SELECT count(*) FROM raw_himalayas.jobs")
    # Next day the feed also shows items published 2 and 5 days before the newest one.
    run(base["jobs"] + late_copies(2, "late2d") + late_copies(5, "late5d"))
    caught_by_lag, missed = n("late2d"), n("late5d")
    assert caught_by_lag > 0  # inside the 3-day cursor lag
    assert missed == 0  # older than the lag: the regular run skips it
    # Backfill: a stateless window that does not move the regular cursor.
    start = datetime.fromtimestamp(newest, UTC) - timedelta(days=6)
    run(base["jobs"] + late_copies(2, "late2d") + late_copies(5, "late5d"), since=start)
    backfilled = n("late5d")
    assert backfilled == caught_by_lag
    total = _scalar(clean_db, "SELECT count(*) FROM raw_himalayas.jobs")
    assert total == day1 + caught_by_lag + backfilled
    record(
        raw_rows_day1=day1,
        late_2d_caught_by_lag=caught_by_lag,
        late_5d_after_regular_run=missed,
        late_5d_after_backfill=backfilled,
        raw_rows_final=total,
        backfill_command=f"make backfill START={start.date()} END={datetime.now(UTC).date()}",
    )


# --------------------------------------------------------------------------------------------
# g) Prompt change → sensor → re-extraction, old rows kept
# --------------------------------------------------------------------------------------------
def test_g_prompt_change(
    defs: dg.Definitions,  # noqa: F811
    clean_db: str,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    record: Any,
) -> None:
    rules = test_settings.model_copy(update={"llm_provider": "rules"})
    _ingest_all(rules)
    v1 = asyncio.run(run_extraction(settings=rules, prompt_name="extract_v1"))
    sensor = defs.resolve_sensor_def("prompt_version_sensor")

    v2_settings = rules.model_copy(
        update={"extract_prompt": "extract_v2", "reextract_on_prompt_change": True}
    )
    monkeypatch.setattr(resources, "get_settings", lambda: v2_settings)
    monkeypatch.setattr(automation, "get_settings", lambda: v2_settings)
    tick = sensor.evaluate_tick(dg.build_sensor_context(resources=_resources(clean_db)))
    assert [r.run_key for r in tick.run_requests or []] == ["reextract-rules_v2"]
    again = sensor.evaluate_tick(
        dg.build_sensor_context(resources=_resources(clean_db), cursor=tick.cursor)
    )
    assert not again.run_requests  # the cursor makes the change fire once

    # What the requested reextract run does (same function the job calls):
    v2 = asyncio.run(run_extraction(settings=v2_settings, prompt_name="extract_v2"))
    versions = _versions(clean_db)
    assert versions["rules_v1"]["ok"] == v1.ok  # old rows kept for comparison
    assert versions["rules_v2"]["ok"] == v2.ok == v1.ok
    rerun = asyncio.run(run_extraction(settings=v2_settings, prompt_name="extract_v2"))
    assert rerun.cache_hits == v2.ok
    record(
        sensor_run_key=tick.run_requests[0].run_key if tick.run_requests else None,
        rows_by_version=versions,
        rerun_cache_hits=rerun.cache_hits,
        dbt_switch="DBT_CURRENT_PROMPT_VERSION=rules_v2 make dbt-build",
    )


# --------------------------------------------------------------------------------------------
# h) Embedding model change, blue/green
# --------------------------------------------------------------------------------------------
class _OtherHashing(HashingEmbedder):
    """A second, different 'model' for the drill (salted words → different vectors)."""

    model_id = "hashing-test-embedder-green"

    def embed(self, texts: list[str]) -> Any:
        return super().embed([" ".join(f"g{w}" for w in t.split()) for t in texts])

    embed_query = embed


def test_h_embedding_blue_green(clean_db: str, test_settings: Settings, record: Any) -> None:
    seed_vacancies(clean_db)
    blue, green = HashingEmbedder(), _OtherHashing()
    build_index(test_settings, embedder=blue, database_url=clean_db)
    query = "Airflow dbt data engineer"

    def hits(emb: HashingEmbedder) -> int:
        with psycopg.connect(clean_db) as conn:
            qv = emb.embed_query([query])[0]
            return len(search(conn, query, qv, emb.model_id, mode="vector", engine="python"))

    with psycopg.connect(clean_db) as conn:
        total = coverage(conn, blue.model_id).chunks
        with pytest.raises(SwitchError):
            switch(conn, green.model_id)  # nothing prepared yet: refused, live untouched
        prepared = prepare(conn, green, batch_size=4)
        live_after_prepare = live_models(conn)
        assert live_after_prepare == {blue.model_id: total}
    assert hits(blue) > 0  # still serving blue
    assert hits(green) == 0
    with psycopg.connect(clean_db) as conn:
        switched = switch(conn, green.model_id)
        live_after_switch = live_models(conn)
    assert live_after_switch == {green.model_id: total}
    assert hits(green) > 0
    assert hits(blue) == 0
    with psycopg.connect(clean_db) as conn:
        with pytest.raises(SwitchError):
            retire(conn, green.model_id)  # cannot retire what is live
        rolled_back = switch(conn, blue.model_id)  # rollback: blue vectors still cached
        assert live_models(conn) == {blue.model_id: total}
        switch(conn, green.model_id)
        retired = retire(conn, blue.model_id)
    record(
        chunks=total,
        green_prepared=prepared,
        live_after_prepare=live_after_prepare,
        switched=switched,
        live_after_switch=live_after_switch,
        rollback_rows=rolled_back,
        blue_cache_rows_retired=retired,
    )


# --------------------------------------------------------------------------------------------
# Retention on fixture data
# --------------------------------------------------------------------------------------------
def test_retention_on_fixture(clean_db: str, test_settings: Settings, record: Any) -> None:
    _ingest_all(test_settings)
    old = datetime.now(UTC) - timedelta(days=200)
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE raw_dou.jobs SET published_at = %s", (old,))
        conn.execute("UPDATE core.vacancies SET last_seen_at = %s WHERE source = 'dou'", (old,))
    live_before = _scalar(clean_db, "SELECT count(*) FROM core.vacancies WHERE archived_at IS NULL")
    dry = run_retention(clean_db, dry_run=True)
    real = run_retention(clean_db)
    again = run_retention(clean_db)
    live_after = _scalar(clean_db, "SELECT count(*) FROM core.vacancies WHERE archived_at IS NULL")
    assert dry == real
    assert again.raw_descriptions_purged == again.vacancies_archived == 0
    assert live_after == live_before - real.vacancies_archived
    record(
        dry_run=dry.__dict__,
        run=real.__dict__,
        rerun=again.__dict__,
        live_vacancies_before=live_before,
        live_vacancies_after=live_after,
    )
