"""DOU (jobs.dou.ua) vacancy RSS feeds, one feed per category.

Each feed holds the latest ~25 vacancies of a category with the full description. Title format:
"<position> в <company>, <salary?>, <locations...>". Salaries on DOU are monthly.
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
from jobpulse.ingestion.sources.rss import entry_published, parse_feed, parse_salary

FEED_URL = "https://jobs.dou.ua/vacancies/feeds/"
DEFAULT_CATEGORIES: tuple[str, ...] = ("Data Engineer", "AI/ML", "Data Science")
SOURCE = "dou"

_TITLE_RE = re.compile(
    r"^(?P<position>.+) в (?P<company>[^,]+(?:, (?:Inc|LLC|Ltd|Limited|GmbH|Corp|S\.A|B\.V)\.?)?)"
    r"(?:, (?P<rest>.*))?$"
)
_ID_RE = re.compile(r"/vacancies/(\d+)/")
_REMOTE_WORDS = ("віддалено", "удаленно", "remote")


def parse_title(title: str) -> dict[str, Any]:
    m = _TITLE_RE.match(title.strip())
    if not m:
        return {"position": title.strip(), "company": None, "locations": [], "salary": None}
    rest = [p.strip() for p in (m.group("rest") or "").split(",") if p.strip()]
    salary = next((p for p in rest if parse_salary(p)[0] or parse_salary(p)[1]), None)
    locations = [p for p in rest if p != salary]
    return {
        "position": m.group("position").strip(),
        "company": m.group("company").strip(),
        "locations": locations,
        "salary": salary,
    }


def map_entry(entry: dict[str, Any], category: str) -> RawJob | None:
    link = str(entry.get("link", ""))
    m = _ID_RE.search(link)
    published = entry_published(entry)
    if not m or published is None:
        return None
    parsed = parse_title(str(entry.get("title", "")))
    lo, hi, cur = parse_salary(parsed["salary"]) if parsed["salary"] else (None, None, None)
    locs: list[str] = parsed["locations"]
    return RawJob(
        source_item_id=m.group(1),
        url=link.split("?")[0],
        title=parsed["position"],
        company=parsed["company"],
        location_raw=", ".join(locs) or None,
        is_remote=any(w in loc.lower() for loc in locs for w in _REMOTE_WORDS),
        tags=[category],
        salary_min=lo,
        salary_max=hi,
        salary_currency=cur,
        salary_period="month" if (lo or hi) else None,
        published_at=published,
        description_raw=str(entry.get("summary", "")) or None,
        text_completeness="full",
        fetched_at=now_utc(),
    )


def dou_source(
    client: PoliteClient,
    *,
    categories: Sequence[str] = DEFAULT_CATEGORIES,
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
        for category in categories:
            resp = client.get(FEED_URL, params={"category": category})
            for entry in parse_feed(resp.text):
                row = map_entry(entry, category)
                if row is None:
                    counter.drop("unparseable")
                    continue
                reason = drop_reason(row["title"], [], None)
                if reason:
                    counter.drop(reason)
                    continue
                counter.keep()
                yield row
        counter.log()

    return jobs
