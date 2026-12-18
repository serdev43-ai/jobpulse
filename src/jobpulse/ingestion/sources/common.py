"""Shared shape of raw rows and dlt column hints.

Every source maps its items into the same small set of columns (renaming only — values keep the
type the API sent, so a type change upstream hits the dlt data-type contract instead of being
silently coerced). Only fields we need are kept (data minimisation).
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

import dlt
from dlt.common.schema.typing import TColumnSchema, TSchemaContractDict

from jobpulse.logging import get_logger

log = get_logger(__name__)


class RawJob(TypedDict, total=False):
    source_item_id: str
    url: str
    title: str
    company: str | None
    location_raw: str | None
    is_remote: bool | None
    tags: list[str]
    salary_min: Any
    salary_max: Any
    salary_currency: str | None
    salary_period: str | None
    published_at: datetime
    description_raw: str | None
    text_completeness: str  # "full" | "summary"
    fetched_at: datetime


RAW_COLUMNS: dict[str, TColumnSchema] = {
    "source_item_id": {"data_type": "text", "nullable": False},
    "url": {"data_type": "text", "nullable": False},
    "title": {"data_type": "text", "nullable": False},
    "company": {"data_type": "text"},
    "location_raw": {"data_type": "text"},
    "is_remote": {"data_type": "bool"},
    "tags": {"data_type": "json"},
    "salary_min": {"data_type": "double"},
    "salary_max": {"data_type": "double"},
    "salary_currency": {"data_type": "text"},
    "salary_period": {"data_type": "text"},
    "published_at": {"data_type": "timestamp", "nullable": False},
    "description_raw": {"data_type": "text"},
    "text_completeness": {"data_type": "text"},
    "fetched_at": {"data_type": "timestamp", "nullable": False},
}

# Columns are declared up front, so new upstream fields never reach the table ("freeze"),
# and a changed data type fails the load instead of creating a variant column.
RAW_CONTRACT: TSchemaContractDict = {"tables": "evolve", "columns": "freeze", "data_type": "freeze"}

# Late-arriving items (published days ago, visible only now) are re-read for this long.
CURSOR_LAG_SECONDS = 3 * 24 * 3600


def default_initial_value(lookback_days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=lookback_days)


def now_utc() -> datetime:
    return datetime.now(UTC)


class DropCounter:
    """Counts kept/dropped items per reason and logs one summary line per resource run."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.counts: Counter[str] = Counter()

    def keep(self) -> None:
        self.counts["kept"] += 1

    def drop(self, reason: str) -> None:
        self.counts[f"dropped_{reason}"] += 1

    def log(self) -> None:
        log.info("relevance_filter", source=self.source, **dict(self.counts))


def make_cursor(
    lookback_days: int, since: datetime | None = None, until: datetime | None = None
) -> dlt.sources.incremental[datetime]:
    """Incremental cursor on `published_at`.

    Normal runs: stateful — dlt remembers the max `published_at` it has seen and the next run
    only keeps newer items; `lag` re-reads the last 3 days so late-arriving items are caught
    (merge on primary key makes the overlap harmless).
    Backfills (`since` given): a stateless window [since, until) that does not touch the stored
    cursor, so a backfill never moves the regular run's position.
    """
    if since is not None:
        return dlt.sources.incremental(
            "published_at",
            initial_value=since,
            end_value=until or now_utc(),
            last_value_func=max,
            on_cursor_value_missing="exclude",
        )
    return dlt.sources.incremental(
        "published_at",
        initial_value=default_initial_value(lookback_days),
        last_value_func=max,
        lag=CURSOR_LAG_SECONDS,
        on_cursor_value_missing="exclude",
    )
