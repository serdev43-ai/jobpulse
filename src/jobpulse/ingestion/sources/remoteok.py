"""Remote OK (remoteok.com) public API.

One JSON array; element 0 is the legal notice (attribution + follow link-back required), the
rest are the latest ~100 jobs. No paging, so a daily run sees only what is fresh that day.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

import dlt

from jobpulse.ingestion.http import PoliteClient
from jobpulse.ingestion.relevance import drop_reason
from jobpulse.ingestion.sources.common import (
    RAW_COLUMNS,
    RAW_CONTRACT,
    DropCounter,
    RawJob,
    make_cursor,
    now_utc,
)

API_URL = "https://remoteok.com/api"
SOURCE = "remoteok"


def map_job(job: dict[str, Any]) -> RawJob | None:
    job_id, date = job.get("id"), job.get("date")
    if not job_id or not date:
        return None
    lo, hi = job.get("salary_min"), job.get("salary_max")
    has_salary = bool(lo) or bool(hi)
    return RawJob(
        source_item_id=str(job_id),
        url=str(job.get("url")),
        title=str(job.get("position", "")).strip(),
        company=job.get("company"),
        location_raw=job.get("location") or "Worldwide",
        is_remote=True,
        tags=list(job.get("tags") or []),
        # 0 means "not given" on Remote OK; salaries there are yearly USD.
        salary_min=lo if has_salary else None,
        salary_max=hi if has_salary else None,
        salary_currency="USD" if has_salary else None,
        salary_period="year" if has_salary else None,
        published_at=datetime.fromisoformat(str(date)),
        description_raw=job.get("description"),
        text_completeness="full",
        fetched_at=now_utc(),
    )


def remoteok_source(
    client: PoliteClient,
    *,
    lookback_days: int = 30,
    since: datetime | None = None,
    until: datetime | None = None,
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
        payload = client.get(API_URL).json()
        for job in payload:
            if "legal" in job:  # terms notice, not a job
                continue
            row = map_job(job)
            if row is None:
                counter.drop("unparseable")
                continue
            reason = drop_reason(row["title"], row["tags"], [row["location_raw"] or ""])
            if reason:
                counter.drop(reason)
                continue
            counter.keep()
            yield row
        counter.log()

    return jobs
