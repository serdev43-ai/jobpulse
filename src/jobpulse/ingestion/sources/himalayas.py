"""Himalayas (himalayas.app) public jobs API — search endpoint, newest first.

Search returns 20 jobs per page (`page=` paging, no cursor). We query a few role keywords sorted
by recency and stop paging once a page is entirely older than the incremental cursor or the page
cap is reached. Responses are cached by Himalayas for up to an hour, so we run at most daily.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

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

SEARCH_URL = "https://himalayas.app/jobs/api/search"
DEFAULT_QUERIES: tuple[str, ...] = (
    "data engineer",
    "analytics engineer",
    "machine learning engineer",
    "ai engineer",
)
SOURCE = "himalayas"
MAX_PAGES_PER_QUERY = 5


def map_job(job: dict[str, Any]) -> RawJob | None:
    guid = job.get("guid")
    pub = job.get("pubDate")
    if not guid or pub is None:
        return None
    period = {"annual": "year", "monthly": "month", "hourly": "hour"}.get(
        str(job.get("salaryPeriod") or "").lower()
    )
    locations = job.get("locationRestrictions") or []
    return RawJob(
        # guid is the canonical job URL; its path ("companies/<co>/jobs/<slug>") is unique.
        source_item_id=urlsplit(str(guid)).path.strip("/") or str(guid),
        url=str(guid),
        title=str(job.get("title", "")).strip(),
        company=job.get("companyName"),
        location_raw=", ".join(locations) if locations else "Worldwide",
        is_remote=True,
        tags=list(job.get("categories") or []),
        salary_min=job.get("minSalary"),
        salary_max=job.get("maxSalary"),
        salary_currency=job.get("currency"),
        salary_period=period,
        published_at=datetime.fromtimestamp(int(pub), tz=UTC),
        description_raw=job.get("description"),
        text_completeness="full",
        fetched_at=now_utc(),
    )


def himalayas_source(
    client: PoliteClient,
    *,
    queries: Sequence[str] = DEFAULT_QUERIES,
    lookback_days: int = 30,
    since: datetime | None = None,
    until: datetime | None = None,
    max_pages: int = MAX_PAGES_PER_QUERY,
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
        # start_value already includes the lag window: items older than it are known.
        floor: datetime = published_at.start_value or default_initial_value(lookback_days)
        for q in queries:
            for page in range(1, max_pages + 1):
                data = client.get(SEARCH_URL, params={"q": q, "sort": "recent", "page": page})
                batch = data.json().get("jobs") or []
                if not batch:
                    break
                oldest: datetime | None = None
                for job in batch:
                    row = map_job(job)
                    if row is None:
                        counter.drop("unparseable")
                        continue
                    oldest = min(oldest or row["published_at"], row["published_at"])
                    locations = job.get("locationRestrictions") or []
                    reason = drop_reason(row["title"], [], locations)
                    if reason:
                        counter.drop(reason)
                        continue
                    counter.keep()
                    yield row
                if oldest is not None and oldest < floor:
                    break
        counter.log()

    return jobs
