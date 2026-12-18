"""Djinni (djinni.co) public RSS, filtered by primary keyword.

Items carry position title, full description and category; no company name. RSS only — the
vacancy pages are never fetched (see docs/sources.md).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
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
from jobpulse.ingestion.sources.rss import entry_published, parse_feed

FEED_URL = "https://djinni.co/jobs/rss/"
DEFAULT_KEYWORDS: tuple[str, ...] = ("Data Engineer",)
SOURCE = "djinni"
_ID_RE = re.compile(r"/jobs/(\d+)-")


def map_entry(entry: dict[str, Any]) -> RawJob | None:
    link = str(entry.get("link", ""))
    m = _ID_RE.search(link)
    published = entry_published(entry)
    if not m or published is None:
        return None
    tags = [str(t.get("term")) for t in entry.get("tags", []) if t.get("term")]
    return RawJob(
        source_item_id=m.group(1),
        url=link.split("?")[0],
        title=str(entry.get("title", "")).strip(),
        company=None,
        location_raw=None,
        is_remote=None,
        tags=tags,
        salary_min=None,
        salary_max=None,
        salary_currency=None,
        salary_period=None,
        published_at=published,
        description_raw=str(entry.get("summary", "")) or None,
        text_completeness="full",
        fetched_at=now_utc(),
    )


def djinni_source(
    client: PoliteClient,
    *,
    keywords: Sequence[str] = DEFAULT_KEYWORDS,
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
        for kw in keywords:
            resp = client.get(FEED_URL, params={"primary_keyword": kw})
            for entry in parse_feed(resp.text):
                row = map_entry(entry)
                if row is None:
                    counter.drop("unparseable")
                    continue
                # Title only: the feed category ("Data Engineer") is attached to unrelated roles.
                reason = drop_reason(row["title"], [], None)
                if reason:
                    counter.drop(reason)
                    continue
                counter.keep()
                yield row
        counter.log()

    return jobs
