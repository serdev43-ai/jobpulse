"""Run dlt ingestion for one or all sources.

    python -m jobpulse.ingestion.pipeline --source dou
    python -m jobpulse.ingestion.pipeline --source all
    python -m jobpulse.ingestion.pipeline --source himalayas --since 2026-12-01   # backfill window

Each source loads into its own dataset `raw_<source>` (table `jobs`). dlt keeps the incremental
cursor in the destination (`_dlt_pipeline_state`), so a fresh container still resumes where the
last run stopped. Load info is logged as JSON and persisted by dlt in `_dlt_loads`.
"""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import dlt
from dlt.common.pipeline import LoadInfo

from jobpulse.config import Settings, get_settings
from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.sources.arbeitnow import arbeitnow_source
from jobpulse.ingestion.sources.djinni import djinni_source
from jobpulse.ingestion.sources.dou import dou_source
from jobpulse.ingestion.sources.himalayas import himalayas_source
from jobpulse.ingestion.sources.remoteok import remoteok_source
from jobpulse.logging import bind_context, configure_logging, get_logger

log = get_logger(__name__)

SourceFactory = Callable[..., Any]
SOURCES: dict[str, SourceFactory] = {
    "dou": dou_source,
    "djinni": djinni_source,
    "himalayas": himalayas_source,
    "arbeitnow": arbeitnow_source,
    "remoteok": remoteok_source,
}


def make_pipeline(source: str, settings: Settings, *, database_url: str | None = None) -> Any:
    return dlt.pipeline(
        pipeline_name=f"jobpulse_{source}",
        destination=dlt.destinations.postgres(credentials=database_url or settings.database_url),
        dataset_name=f"raw_{source}",
        pipelines_dir=settings.dlt_pipelines_dir,
    )


def run_source(
    source: str,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    settings: Settings | None = None,
    client: PoliteClient | None = None,
    database_url: str | None = None,
) -> LoadInfo:
    settings = settings or get_settings()
    factory = SOURCES[source]
    bind_context(source=source)
    own_client = client is None
    http = client or PoliteClient(settings)
    try:
        resource = factory(
            http, lookback_days=settings.ingest_lookback_days, since=since, until=until
        )
        pipeline = make_pipeline(source, settings, database_url=database_url)
        info: LoadInfo = pipeline.run(resource)
    finally:
        if own_client:
            http.close()
    rows = pipeline.last_trace.last_normalize_info.row_counts if pipeline.last_trace else {}
    log.info(
        "load_finished",
        dataset=pipeline.dataset_name,
        loads=list(info.loads_ids),
        rows=dict(rows),
        has_failed_jobs=info.has_failed_jobs,
    )
    return info


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--source", default="all", choices=["all", *SOURCES])
    parser.add_argument("--since", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    parser.add_argument("--until", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    bind_context(run_id=str(uuid.uuid4()))
    names = list(SOURCES) if args.source == "all" else [args.source]
    failed: list[str] = []
    with PoliteClient(settings) as client:
        for name in names:
            try:
                run_source(
                    name, since=args.since, until=args.until, settings=settings, client=client
                )
            except Exception:
                # One broken source must not block the others; the run still exits non-zero.
                log.exception("source_failed", source=name)
                failed.append(name)
    if failed:
        raise SystemExit(f"failed sources: {', '.join(failed)}")


if __name__ == "__main__":
    main()
