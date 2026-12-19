"""Jobs, the daily schedule and sensors.

Only ingestion is scheduled (06:17 Europe/Kyiv, yesterday's UTC partition). Everything
downstream follows through declarative automation (AutomationCondition.eager): extraction
runs when its core partition changes, dbt models when any upstream changes. One schedule +
eager conditions means backfills and manual runs propagate the same way as the daily run.
"""

import asyncio
from datetime import UTC, timedelta
from typing import Any

import dagster as dg

from jobpulse.alerts import send_telegram
from jobpulse.config import get_settings
from jobpulse.extraction.extractor import prompt_version_for, run_extraction
from jobpulse.extraction.prompts import load_prompt
from jobpulse.ingestion.pipeline import SOURCES
from jobpulse.logging import get_logger
from jobpulse.orchestration.assets import CORE, NET_RETRY, raw_key
from jobpulse.orchestration.resources import LLMResource, PostgresResource

log = get_logger(__name__)

daily_ingest_job = dg.define_asset_job(
    "daily_ingest",
    selection=dg.AssetSelection.assets(CORE, *(raw_key(s) for s in SOURCES)),
    op_retry_policy=NET_RETRY,
    tags={"jobpulse/kind": "ingest"},
    description="All sources for one UTC day of published_at, then core.vacancies.",
)


@dg.schedule(
    job=daily_ingest_job,
    cron_schedule="17 6 * * *",
    execution_timezone="Europe/Kyiv",
    description="Yesterday's partition every morning (06:17 Kyiv = after the UTC day closed).",
)
def daily_ingest_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
    day = (context.scheduled_execution_time.astimezone(UTC) - timedelta(days=1)).date().isoformat()
    return dg.RunRequest(run_key=day, partition_key=day)


# Evaluates the eager conditions (extraction, dbt). Dagster's default automation sensor ships
# stopped; this one runs from the start so downstream assets follow ingestion without a click.
automation_sensor = dg.AutomationConditionSensorDefinition(
    "jobpulse_automation",
    target=dg.AssetSelection.all(),
    default_status=dg.DefaultSensorStatus.RUNNING,
    minimum_interval_seconds=60,
    run_tags={"jobpulse/kind": "automation"},
    description="Runs extraction and dbt models when their upstream partitions change.",
)


# --- Re-extraction after a prompt / model change ------------------------------------------


@dg.op(pool="llm", retry_policy=NET_RETRY)
def reextract_all(
    context: dg.OpExecutionContext, postgres: PostgresResource, llm: LLMResource
) -> None:
    """Extract every canonical vacancy with the current prompt/model (cache skips known texts)."""
    settings = llm.apply(postgres.settings())
    provider = llm.build(settings)

    async def _run() -> Any:
        try:
            return await run_extraction(settings=settings, provider=provider)
        finally:
            await provider.aclose()

    stats = asyncio.run(_run())
    context.log.info(f"re-extraction done: {stats}")


@dg.job(
    tags={"jobpulse/kind": "reextract"}, description="Re-extract all vacancies (make reextract)."
)
def reextract_job() -> None:
    reextract_all()


def current_prompt_version(llm: LLMResource, postgres: PostgresResource) -> tuple[str, str]:
    settings = llm.apply(postgres.settings())
    provider = llm.build(settings)
    try:
        return prompt_version_for(provider, load_prompt(settings.extract_prompt)), provider.model_id
    finally:
        asyncio.run(provider.aclose())


@dg.sensor(
    job=reextract_job, minimum_interval_seconds=3600, default_status=dg.DefaultSensorStatus.RUNNING
)
def prompt_version_sensor(
    context: dg.SensorEvaluationContext, postgres: PostgresResource, llm: LLMResource
) -> dg.SensorResult | dg.SkipReason:
    """Alerts (default) or launches re-extraction when the prompt file's version changes."""
    version, model_id = current_prompt_version(llm, postgres)
    with postgres.connect() as conn:
        row = conn.execute(
            """SELECT prompt_version FROM core.extractions WHERE model_id = %s
               ORDER BY extracted_at DESC LIMIT 1""",
            (model_id,),
        ).fetchone()
    last = row[0] if row else None
    if last is None or last == version:
        return dg.SkipReason(f"prompt version unchanged ({version})")
    if context.cursor == version:
        return dg.SkipReason(f"already handled change {last} → {version}")
    msg = f"prompt version changed for {model_id}: {last} → {version}"
    if not get_settings().reextract_on_prompt_change:
        log.warning("prompt_version_changed", last=last, current=version, model_id=model_id)
        send_telegram(f"jobpulse: {msg}. Run `make reextract` to re-extract.")
        return dg.SensorResult(skip_reason=f"{msg}; alert only (REEXTRACT_ON_PROMPT_CHANGE=false)",
                               cursor=version)  # fmt: skip
    return dg.SensorResult(
        run_requests=[
            dg.RunRequest(run_key=f"reextract-{version}", tags={"jobpulse/prompt": version})
        ],
        cursor=version,
    )


# --- Taxonomy review -------------------------------------------------------------------------


@dg.op
def report_unmapped_skills(context: dg.OpExecutionContext, postgres: PostgresResource) -> None:
    with postgres.connect() as conn:
        rows = conn.execute(
            """SELECT raw_skill_key, n_vacancies FROM core.skill_unmapped
               ORDER BY n_vacancies DESC, raw_skill_key LIMIT 30"""
        ).fetchall()
    context.log.info("Top unmapped skills: " + ", ".join(f"{k} ({n})" for k, n in rows))


@dg.job(description="Lists unmapped skills so the taxonomy seed can be extended.")
def taxonomy_review_job() -> None:
    report_unmapped_skills()


@dg.sensor(
    job=taxonomy_review_job,
    minimum_interval_seconds=3600,
    default_status=dg.DefaultSensorStatus.RUNNING,
)
def unmapped_skills_sensor(
    context: dg.SensorEvaluationContext, postgres: PostgresResource
) -> dg.SensorResult | dg.SkipReason:
    threshold = get_settings().taxonomy_review_threshold
    with postgres.connect() as conn:
        row = conn.execute("SELECT count(*) FROM core.skill_unmapped").fetchone()
    n = int(row[0]) if row else 0
    previous = int(context.cursor or 0)
    if n < threshold or n <= previous:
        return dg.SensorResult(
            skip_reason=f"{n} unmapped skills (threshold {threshold})", cursor=str(max(n, previous))
        )
    log.warning("taxonomy_review_needed", unmapped=n, threshold=threshold)
    return dg.SensorResult(
        run_requests=[
            dg.RunRequest(run_key=f"unmapped-{n}", tags={"needs-taxonomy-review": "true"})
        ],
        cursor=str(n),
    )


# --- Alerts ----------------------------------------------------------------------------------


@dg.run_failure_sensor(default_status=dg.DefaultSensorStatus.RUNNING)
def alert_on_run_failure(context: dg.RunFailureSensorContext) -> None:
    run = context.dagster_run
    message = context.failure_event.message or "no message"
    log.error("run_failed", job=run.job_name, run_id=run.run_id, message=message[:500])
    send_telegram(f"jobpulse run failed: {run.job_name} ({run.run_id[:8]})\n{message[:500]}")
