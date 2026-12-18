"""Retention job from docs/pii_policy.md.

* Raw vacancy descriptions older than 90 days are purged (set to NULL) in every raw_<source>.jobs
  — raw text is the only place where un-redacted data could exist.
* Vacancies whose last_seen_at is older than 180 days are archived (archived_at set): they stay
  for historical marts but are excluded from search, RAG and the API.

    python -m jobpulse.clean.retention [--dry-run]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

import psycopg

from jobpulse.clean.build_core import raw_sources
from jobpulse.config import get_settings
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)

RAW_TEXT_DAYS = 90
ARCHIVE_DAYS = 180


@dataclass(frozen=True)
class RetentionStats:
    raw_descriptions_purged: int
    vacancies_archived: int


def run_retention(
    database_url: str | None = None,
    *,
    raw_text_days: int = RAW_TEXT_DAYS,
    archive_days: int = ARCHIVE_DAYS,
    dry_run: bool = False,
) -> RetentionStats:
    url = database_url or get_settings().database_url
    purged = 0
    with psycopg.connect(url) as conn:
        for source in raw_sources(conn):
            cur = conn.execute(
                f"""UPDATE raw_{source}.jobs SET description_raw = NULL
                    WHERE description_raw IS NOT NULL
                      AND published_at < now() - make_interval(days => %s)""".encode(),  # noqa: S608
                (raw_text_days,),
            )
            purged += cur.rowcount
        cur = conn.execute(
            """UPDATE core.vacancies SET archived_at = now()
               WHERE archived_at IS NULL AND last_seen_at < now() - make_interval(days => %s)""",
            (archive_days,),
        )
        archived = cur.rowcount
        if dry_run:
            conn.rollback()
    stats = RetentionStats(purged, archived)
    log.info("retention_done", dry_run=dry_run, **stats.__dict__)
    return stats


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Apply the data retention policy")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    run_retention(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
