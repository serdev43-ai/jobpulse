"""Dagster entry point: `dagster dev -m jobpulse.orchestration.definitions`."""

import dagster as dg
from dagster_dbt import DbtCliResource
from dagster_dlt import DagsterDltResource

from jobpulse.config import get_settings
from jobpulse.logging import configure_logging
from jobpulse.orchestration.assets import INGESTION_ASSETS, core_vacancies, vacancy_extractions
from jobpulse.orchestration.automation import (
    alert_on_run_failure,
    automation_sensor,
    daily_ingest_job,
    daily_ingest_schedule,
    prompt_version_sensor,
    reextract_job,
    taxonomy_review_job,
    unmapped_skills_sensor,
)
from jobpulse.orchestration.dbt import DBT_PROJECT, jobpulse_dbt_assets
from jobpulse.orchestration.demo import demo_export
from jobpulse.orchestration.embeddings import vacancy_chunks, vacancy_embeddings
from jobpulse.orchestration.resources import LLMResource, PostgresResource
from jobpulse.orchestration.retention import data_retention, retention_job, retention_schedule

_settings = get_settings()
configure_logging(_settings.log_level, json=_settings.log_json)

# Each step is a separate process that imports dagster + dbt + dlt (~300-500 MB). Two at a time
# keeps the stack inside a laptop Docker VM; five parallel ingestion steps once starved Postgres.
EXECUTOR = dg.multiprocess_executor.configured({"max_concurrent": 2})

defs = dg.Definitions(
    executor=EXECUTOR,
    assets=[
        *INGESTION_ASSETS,
        core_vacancies,
        vacancy_extractions,
        jobpulse_dbt_assets,
        vacancy_chunks,
        vacancy_embeddings,
        data_retention,
        demo_export,
    ],
    jobs=[daily_ingest_job, reextract_job, taxonomy_review_job, retention_job],
    schedules=[daily_ingest_schedule, retention_schedule],
    sensors=[
        automation_sensor,
        prompt_version_sensor,
        unmapped_skills_sensor,
        alert_on_run_failure,
    ],
    resources={
        "postgres": PostgresResource(database_url=dg.EnvVar("DATABASE_URL")),
        "llm": LLMResource(provider=_settings.llm_provider, model=_settings.llm_model),
        "dlt": DagsterDltResource(),
        "dbt": DbtCliResource(project_dir=DBT_PROJECT),
    },
)
