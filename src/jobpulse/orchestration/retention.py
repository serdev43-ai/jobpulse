"""Retention policy (docs/pii_policy.md) as a scheduled Dagster asset.

Not partitioned: the policy is "everything older than N days", evaluated against now(), so one
weekly run is complete and a rerun is a no-op. Counts go to the materialization metadata, so the
Dagster UI shows how much raw text was purged and how many vacancies were archived each week.
"""

import dagster as dg

from jobpulse.clean.retention import ARCHIVE_DAYS, RAW_TEXT_DAYS, run_retention
from jobpulse.orchestration.resources import PostgresResource

RETENTION = dg.AssetKey(["core", "retention"])


@dg.asset(
    key=RETENTION,
    group_name="governance",
    kinds={"postgres"},
    description=(
        f"Purges raw descriptions older than {RAW_TEXT_DAYS} days and archives vacancies unseen "
        f"for {ARCHIVE_DAYS} days (docs/pii_policy.md)."
    ),
)
def data_retention(
    context: dg.AssetExecutionContext, postgres: PostgresResource
) -> dg.MaterializeResult[None]:
    stats = run_retention(postgres.database_url)
    context.log.info(f"retention: {stats}")
    return dg.MaterializeResult(
        metadata={
            "raw_descriptions_purged": stats.raw_descriptions_purged,
            "vacancies_archived": stats.vacancies_archived,
            "raw_text_days": RAW_TEXT_DAYS,
            "archive_days": ARCHIVE_DAYS,
        }
    )


retention_job = dg.define_asset_job(
    "retention", selection=dg.AssetSelection.assets(RETENTION), tags={"jobpulse/kind": "retention"}
)

retention_schedule = dg.ScheduleDefinition(
    job=retention_job,
    cron_schedule="40 3 * * 0",
    execution_timezone="Europe/Kyiv",
    description="Weekly retention run (Sunday 03:40 Kyiv, outside the daily ingest window).",
)
