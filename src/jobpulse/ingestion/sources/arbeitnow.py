"""Arbeitnow (arbeitnow.com) public job-board API — EU (mostly Germany) jobs.

Up to 300 jobs per page ordered by `created_at` desc; follow `links.next`. We keep only remote
Data/AI roles (on-site German jobs are out of scope for "EU-remote").
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import dlt

from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.relevance import drop_reason
from jobpulse.ingestion.sources.common import (
    RAW_COLUMNS,
    RAW_CONTRACT,
    DropCounter,
    RawJob,
    default_initial_value,
    make_cursor,
    now_utc,
)

API_URL = "https://www.arbeitnow.com/api/job-board-api"
SOURCE = "arbeitnow"
MAX_PAGES = 5


def map_job(job: dict[str, Any]) -> RawJob | None:
    slug, created = job.get("slug"), job.get("created_at")
    if not slug or created is None:
        return None
    return RawJob(
        source_item_id=str(slug),
        url=str(job.get("url")),
        title=str(job.get("title", "")).strip(),
        company=job.get("company_name"),
        location_raw=job.get("location"),
        is_remote=job.get("remote"),
        tags=list(job.get("tags") or []),
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        salary_period=None,
        published_at=datetime.fromtimestamp(int(created), tz=UTC),
        description_raw=job.get("description"),
        text_completeness="full",
        fetched_at=now_utc(),
    )


def arbeitnow_source(
    client: PoliteClient,
    *,
    lookback_days: int = 30,
    since: datetime | None = None,
    until: datetime | None = None,
    max_pages: int = MAX_PAGES,
) -> Any:
    cursor = make_cursor(lookback_days, since, until)

    @dlt.resource(
        name="jobs",
        primary_key="source_item_id",
        write_disposition="merge",
        columns=RAW_COLUMNS,
        schema_contract=RAW_CONTRACT,
    )
    def jobs(
        published_at: dlt.sources.incremental[datetime] = cursor,
    ) -> Iterator[RawJob]:
        counter = DropCounter(SOURCE)
        floor: datetime = published_at.start_value or default_initial_value(lookback_days)
        url: str | None = API_URL
        for _ in range(max_pages):
            if not url:
                break
            payload = client.get(url).json()
            batch = payload.get("data") or []
            oldest: datetime | None = None
            for job in batch:
                row = map_job(job)
                if row is None:
                    counter.drop("unparseable")
                    continue
                oldest = min(oldest or row["published_at"], row["published_at"])
                if not row["is_remote"]:
                    counter.drop("not_remote")
                    continue
                reason = drop_reason(row["title"], row["tags"], None)
                if reason:
                    counter.drop(reason)
                    continue
                counter.keep()
                yield row
            if oldest is None or oldest < floor:
                break
            url = (payload.get("links") or {}).get("next")
        counter.log()

    return jobs
