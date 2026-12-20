"""Dagster definitions load, lineage is connected and the schedule targets yesterday's partition."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import dagster as dg
import pytest
from dbt.cli.main import dbtRunner

from tests.conftest import ROOT

pytestmark = pytest.mark.unit

DBT_DIR = ROOT / "dbt" / "jobpulse"


@pytest.fixture(scope="module")
def defs() -> dg.Definitions:
    # The dbt assets are built from the manifest; `dbt parse` is offline and takes seconds.
    if not (DBT_DIR / "target" / "manifest.json").exists():
        args = ["parse", "--quiet", "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)]
        assert dbtRunner().invoke(args).success
    from jobpulse.orchestration.definitions import defs as loaded

    return loaded


def _keys(*names: str) -> set[dg.AssetKey]:
    return {dg.AssetKey(n) for n in names}


def test_assets_and_lineage(defs: dg.Definitions) -> None:
    graph = defs.resolve_asset_graph()
    keys = graph.get_all_asset_keys()
    assert _keys(
        "raw_dou_jobs", "raw_djinni_jobs", "raw_himalayas_jobs", "raw_arbeitnow_jobs",
        "raw_remoteok_jobs", "core_vacancies", "vacancy_extractions", "core_extraction_skills",
        "fct_vacancy", "mart_skill_demand_weekly", "mart_salary_bands", "dim_skill",
    ) <= keys  # fmt: skip
    upstream = dg.AssetSelection.assets("mart_skill_demand_weekly").upstream().resolve(graph)
    assert (
        _keys("raw_dou_jobs", "core_vacancies", "vacancy_extractions", "skill_taxonomy") <= upstream
    )
    index_upstream = dg.AssetSelection.assets("vacancy_embeddings").upstream().resolve(graph)
    assert _keys("vacancy_chunks", "core_vacancies", "fct_vacancy") <= index_upstream
    assert graph.get(dg.AssetKey("vacancy_embeddings")).partitions_def is None


def test_checks_are_declared(defs: dg.Definitions) -> None:
    graph = defs.resolve_asset_graph()
    checks = {(k.asset_key.to_user_string(), k.name) for k in graph.asset_check_keys}
    assert {
        ("core_vacancies", "no_pii"),
        ("core_vacancies", "no_duplicate_vacancy_ids"),
        ("core_vacancies", "some_source_has_rows"),
        ("core_vacancies", "volume_within_3_sigma"),
        ("vacancy_extractions", "validation_failure_rate_below_10pct"),
        ("vacancy_extractions", "versions_present"),
        ("core_extraction_skills", "unmapped_skill_rate_below_15pct"),
        ("vacancy_chunks", "every_vacancy_chunked"),
        ("vacancy_chunks", "no_pii_in_chunks"),
        ("vacancy_embeddings", "all_chunks_embedded"),
        ("vacancy_embeddings", "unit_norm_vectors"),
    } <= checks
    # dbt tests surface as checks too
    assert any(a == "fct_vacancy" and n.startswith("unique_fct_vacancy") for a, n in checks)


def test_partitioned_assets_accept_ranges_in_one_run(defs: dg.Definitions) -> None:
    graph = defs.resolve_asset_graph()
    for name in ("raw_dou_jobs", "core_vacancies", "vacancy_extractions"):
        node: Any = graph.get(dg.AssetKey(name))
        assert node.partitions_def is not None
        assert node.backfill_policy == dg.BackfillPolicy.single_run()
    assert graph.get(dg.AssetKey("fct_vacancy")).partitions_def is None


def test_schedule_requests_yesterdays_partition(defs: dg.Definitions) -> None:
    schedule = defs.resolve_schedule_def("daily_ingest_schedule")
    assert schedule.cron_schedule == "17 6 * * *"
    assert schedule.execution_timezone == "Europe/Kyiv"
    when = datetime(2026, 12, 19, 6, 17, tzinfo=ZoneInfo("Europe/Kyiv"))
    context = dg.build_schedule_context(
        scheduled_execution_time=when, repository_def=defs.get_repository_def()
    )
    request = schedule.evaluate_tick(context).run_requests
    assert request is not None
    assert [r.partition_key for r in request] == ["2026-12-18"]


def test_sensors_and_jobs(defs: dg.Definitions) -> None:
    for name in ("prompt_version_sensor", "unmapped_skills_sensor", "alert_on_run_failure"):
        assert defs.resolve_sensor_def(name) is not None
    auto = defs.resolve_sensor_def("jobpulse_automation")
    assert auto.default_status == dg.DefaultSensorStatus.RUNNING
    for job in ("daily_ingest", "reextract_job", "taxonomy_review_job", "retention"):
        assert defs.resolve_job_def(job) is not None


def test_retention_is_scheduled_weekly(defs: dg.Definitions) -> None:
    schedule = defs.resolve_schedule_def("retention_schedule")
    assert schedule.cron_schedule == "40 3 * * 0"
    assert schedule.job_name == "retention"


def test_demo_export_depends_on_marts_and_index(defs: dg.Definitions) -> None:
    graph = defs.resolve_asset_graph()
    node = graph.get(dg.AssetKey(["serving", "demo_export"]))
    assert dg.AssetKey("vacancy_embeddings") in node.parent_keys
    for parent in node.parent_keys:
        assert graph.get(parent).is_materializable, parent
