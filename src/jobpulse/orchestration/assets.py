"""Partitioned assets: raw_<source>_jobs (dlt) → core_vacancies → vacancy_extractions.

Partitions are UTC days of `published_at`. Every asset accepts a *range* of partitions in one
run (BackfillPolicy.single_run), so a 7-day backfill fetches each feed once, not seven times —
the politeness promise in docs/sources.md holds for backfills too.
"""

import asyncio
import pathlib
import tempfile
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import dagster as dg
import dlt
from dagster_dlt import DagsterDltResource, DagsterDltTranslator, dlt_assets
from dagster_dlt.translator import DltResourceTranslatorData

from jobpulse.clean.build_core import build_core
from jobpulse.config import get_settings
from jobpulse.extraction.extractor import ExtractionStats, prompt_version_for, run_extraction
from jobpulse.extraction.prompts import load_prompt
from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.pipeline import SOURCES, make_pipeline
from jobpulse.orchestration import checks
from jobpulse.orchestration.checks import CheckOutcome
from jobpulse.orchestration.resources import LLMResource, PostgresResource

DAILY = dg.DailyPartitionsDefinition(
    start_date=get_settings().partitions_start_date, timezone="UTC"
)
SINGLE_RUN = dg.BackfillPolicy.single_run()
# Network and LLM work: transient failures are expected; 30 s, 60 s, 120 s (± jitter).
NET_RETRY = dg.RetryPolicy(
    max_retries=3, delay=30, backoff=dg.Backoff.EXPONENTIAL, jitter=dg.Jitter.PLUS_MINUS
)
CORE = dg.AssetKey("core_vacancies")
EXTRACTIONS = dg.AssetKey("vacancy_extractions")
SKILLS = dg.AssetKey("core_extraction_skills")


def raw_key(source: str) -> dg.AssetKey:
    return dg.AssetKey(f"raw_{source}_jobs")


def window(context: dg.AssetExecutionContext) -> tuple[datetime, datetime]:
    tw = context.partition_time_window
    return tw.start, tw.end


def as_dlt_source(source: str, resource: Any) -> Any:
    """Wrap a source's single dlt resource in a dlt source (what dagster-dlt expects).

    The source name equals the pipeline's default schema name, so the dlt schema (and the
    frozen column contract) is the same one `make ingest` uses.
    """

    @dlt.source(name=f"jobpulse_{source}")
    def _source() -> Any:
        return resource

    return _source()


class RawJobsTranslator(DagsterDltTranslator):
    def __init__(self, source: str) -> None:
        self.source = source

    def get_asset_spec(self, data: DltResourceTranslatorData) -> dg.AssetSpec:
        return (
            super()
            .get_asset_spec(data)
            .replace_attributes(
                key=raw_key(self.source),
                deps=[],
                group_name="ingestion",
                description=f"Raw {self.source} postings loaded by dlt into raw_{self.source}.jobs "
                "(merge on source_item_id, frozen column contract).",
            )
            .merge_attributes(tags={"jobpulse/source": self.source})
        )


_DEFINITION_SETTINGS = get_settings().model_copy(
    update={"dlt_pipelines_dir": str(pathlib.Path(tempfile.gettempdir()) / "jobpulse-dlt-defs")}
)


def _ingestion_asset(source: str) -> dg.AssetsDefinition:
    factory = SOURCES[source]

    @dlt_assets(
        # The client is only used when the generator runs; at definition time None is fine.
        dlt_source=as_dlt_source(source, factory(None, since=datetime(2000, 1, 1))),
        dlt_pipeline=make_pipeline(source, _DEFINITION_SETTINGS),
        name=f"ingest_{source}",
        dagster_dlt_translator=RawJobsTranslator(source),
        partitions_def=DAILY,
        backfill_policy=SINGLE_RUN,
        pool=f"source_{source}",
    )
    def _assets(
        context: dg.AssetExecutionContext, dlt: DagsterDltResource, postgres: PostgresResource
    ) -> Iterator[Any]:
        since, until = window(context)
        # A fresh dlt working dir per run: windows are stateless and dlt keeps its state in
        # Postgres, so nothing local is needed - and a crash can't leave a corrupt dir behind.
        with (
            tempfile.TemporaryDirectory(prefix=f"dlt-{source}-") as workdir,
            PoliteClient(postgres.settings()) as client,
        ):
            settings = postgres.settings().model_copy(update={"dlt_pipelines_dir": workdir})
            resource = factory(client, since=since, until=until)
            yield from dlt.run(
                context=context,
                dlt_source=as_dlt_source(source, resource),
                dlt_pipeline=make_pipeline(source, settings, database_url=postgres.database_url),
            )

    return _assets


INGESTION_ASSETS = [_ingestion_asset(s) for s in SOURCES]


def _result(
    name: str, outcome: CheckOutcome, severity: dg.AssetCheckSeverity, asset: dg.AssetKey
) -> dg.AssetCheckResult:
    return dg.AssetCheckResult(
        asset_key=asset,
        check_name=name,
        passed=outcome.passed,
        severity=severity,
        description=outcome.description,
        metadata=dict(outcome.metadata),
    )


ERROR, WARN = dg.AssetCheckSeverity.ERROR, dg.AssetCheckSeverity.WARN


@dg.asset(
    key=CORE,
    deps=[raw_key(s) for s in SOURCES],
    partitions_def=DAILY,
    backfill_policy=SINGLE_RUN,
    group_name="core",
    kinds={"python", "postgres"},
    description="Cleaned, PII-redacted, deduplicated vacancies (core.vacancies).",
    freshness_policy=dg.FreshnessPolicy.time_window(
        fail_window=timedelta(hours=36), warn_window=timedelta(hours=26)
    ),
    check_specs=[
        dg.AssetCheckSpec("no_duplicate_vacancy_ids", asset=CORE, blocking=True),
        dg.AssetCheckSpec("no_pii", asset=CORE, blocking=True),
        dg.AssetCheckSpec("some_source_has_rows", asset=CORE, blocking=True),
        dg.AssetCheckSpec("volume_within_3_sigma", asset=CORE),
    ],
)
def core_vacancies(
    context: dg.AssetExecutionContext, postgres: PostgresResource
) -> dg.MaterializeResult:  # type: ignore[type-arg]  # dagster reads the bare annotation
    since, until = window(context)
    stats = build_core(postgres.database_url, since=since, until=until)
    with postgres.connect() as conn:
        results = [
            _result("no_duplicate_vacancy_ids", checks.duplicate_vacancy_ids(conn), ERROR, CORE),
            _result("no_pii", checks.pii_in_window(conn, since, until), ERROR, CORE),
            _result(
                "some_source_has_rows", checks.sources_nonempty(conn, since, until), ERROR, CORE
            ),
            _result("volume_within_3_sigma", checks.volume_anomaly(conn, since, until), WARN, CORE),
        ]
    return dg.MaterializeResult(
        metadata={
            "raw_rows": stats.raw_rows,
            "upserted": stats.upserted,
            "duplicate_groups": stats.duplicate_groups,
            "non_canonical": stats.non_canonical,
        },
        check_results=results,
    )


EXTRACTION_TABLES = {
    EXTRACTIONS: "Structured fields per vacancy text (core.extractions; append-only, cached by "
    "content_hash + prompt_version + model_id).",
    SKILLS: "Taxonomy-normalised skills per extraction (core.extraction_skills).",
    dg.AssetKey(
        "core_skill_unmapped"
    ): "Raw skills missing from the taxonomy (core.skill_unmapped).",
    dg.AssetKey("core_llm_calls"): "One row per provider call or cache hit (core.llm_calls).",
}


@dg.multi_asset(
    name="extract",
    specs=[
        dg.AssetSpec(
            key,
            deps=[CORE],
            description=description,
            group_name="extraction",
            kinds={"python", "postgres"},
            automation_condition=dg.AutomationCondition.eager(),
        )
        for key, description in EXTRACTION_TABLES.items()
    ],
    partitions_def=DAILY,
    backfill_policy=SINGLE_RUN,
    retry_policy=NET_RETRY,
    pool="llm",
    check_specs=[
        dg.AssetCheckSpec("validation_failure_rate_below_10pct", asset=EXTRACTIONS, blocking=True),
        dg.AssetCheckSpec("versions_present", asset=EXTRACTIONS, blocking=True),
        dg.AssetCheckSpec("unmapped_skill_rate_below_15pct", asset=SKILLS),
    ],
)
def vacancy_extractions(
    context: dg.AssetExecutionContext, postgres: PostgresResource, llm: LLMResource
) -> Iterator[dg.MaterializeResult | dg.AssetCheckResult]:  # type: ignore[type-arg]
    since, until = window(context)
    settings = llm.apply(postgres.settings())
    provider = llm.build(settings)
    version = prompt_version_for(provider, load_prompt(settings.extract_prompt))
    model_id = provider.model_id

    async def _run() -> ExtractionStats:
        try:
            return await run_extraction(
                settings=settings, provider=provider, since=since, until=until
            )
        finally:
            await provider.aclose()

    stats = asyncio.run(_run())
    with postgres.connect() as conn:
        fail, unmapped, versions = checks.extraction_quality(conn, since, until, version, model_id)
    meta = {"prompt_version": version, "model_id": model_id}
    yield dg.MaterializeResult(
        asset_key=EXTRACTIONS,
        metadata={
            **meta,
            "selected": stats.selected,
            "cache_hits": stats.cache_hits,
            "ok": stats.ok,
            "invalid": stats.invalid,
            "failed": stats.failed,
            "provider_calls": stats.provider_calls,
        },
    )
    for key in list(EXTRACTION_TABLES)[1:]:
        yield dg.MaterializeResult(asset_key=key, metadata=meta)
    yield _result("validation_failure_rate_below_10pct", fail, ERROR, EXTRACTIONS)
    yield _result("versions_present", versions, ERROR, EXTRACTIONS)
    yield _result("unmapped_skill_rate_below_15pct", unmapped, WARN, SKILLS)
