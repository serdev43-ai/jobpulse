"""Build `core.vacancies` from all `raw_<source>.jobs` tables.

    python -m jobpulse.clean.build_core                       # everything
    python -m jobpulse.clean.build_core --since 2026-12-01    # one window (Dagster partitions)

Steps per raw row: HTML → text, PII redaction (title + description), language, content hash,
dedup key, region. Rows are upserted on `vacancy_id`, so reruns are idempotent; `first_seen_at`
only ever moves earlier and `last_seen_at` only later. After the upsert, duplicate groups are
recomputed over the whole table (cheap at our scale, and a new vacancy can join an old group).
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from jobpulse.clean.dedup import (
    DEFAULT_SIMILARITY,
    DEFAULT_WINDOW_DAYS,
    dedup_key,
    group_duplicates,
)
from jobpulse.clean.hashing import content_hash, vacancy_id
from jobpulse.clean.normalize import clean_inline, detect_lang, html_to_text
from jobpulse.clean.pii import redact
from jobpulse.config import get_settings
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)

UA_SOURCES = frozenset({"dou", "djinni"})

UPSERT_SQL = """
INSERT INTO core.vacancies AS v (
    vacancy_id, source, source_item_id, source_url, title, company, location_raw, region,
    is_remote, source_tags, source_salary_min, source_salary_max, source_salary_currency,
    source_salary_period, published_at, first_seen_at, last_seen_at, description_clean,
    text_completeness, lang, content_hash, dedup_key, updated_at
) VALUES (
    %(vacancy_id)s, %(source)s, %(source_item_id)s, %(source_url)s, %(title)s, %(company)s,
    %(location_raw)s, %(region)s, %(is_remote)s, %(source_tags)s, %(salary_min)s, %(salary_max)s,
    %(salary_currency)s, %(salary_period)s, %(published_at)s, %(seen_at)s, %(seen_at)s,
    %(description_clean)s, %(text_completeness)s, %(lang)s, %(content_hash)s, %(dedup_key)s, now()
)
ON CONFLICT (vacancy_id) DO UPDATE SET
    source_url = EXCLUDED.source_url,
    title = EXCLUDED.title,
    company = EXCLUDED.company,
    location_raw = EXCLUDED.location_raw,
    region = EXCLUDED.region,
    is_remote = EXCLUDED.is_remote,
    source_tags = EXCLUDED.source_tags,
    source_salary_min = EXCLUDED.source_salary_min,
    source_salary_max = EXCLUDED.source_salary_max,
    source_salary_currency = EXCLUDED.source_salary_currency,
    source_salary_period = EXCLUDED.source_salary_period,
    published_at = EXCLUDED.published_at,
    first_seen_at = LEAST(v.first_seen_at, EXCLUDED.first_seen_at),
    last_seen_at = GREATEST(v.last_seen_at, EXCLUDED.last_seen_at),
    description_clean = EXCLUDED.description_clean,
    text_completeness = EXCLUDED.text_completeness,
    lang = EXCLUDED.lang,
    content_hash = EXCLUDED.content_hash,
    dedup_key = EXCLUDED.dedup_key,
    updated_at = CASE WHEN v.content_hash IS DISTINCT FROM EXCLUDED.content_hash
                      THEN now() ELSE v.updated_at END
"""

PAIRS_SQL = """
SELECT a.vacancy_id AS a, b.vacancy_id AS b
FROM core.vacancies a
JOIN core.vacancies b
  ON a.vacancy_id < b.vacancy_id
 AND (
       a.content_hash = b.content_hash
    OR ((a.source <> b.source
         -- same role re-posted per country by a known company inside one source
         OR (coalesce(a.company, '') <> '' AND lower(a.company) = lower(b.company)))
        AND a.dedup_key %% b.dedup_key
        AND similarity(a.dedup_key, b.dedup_key) >= %(threshold)s
        AND abs(extract(epoch FROM a.published_at - b.published_at)) <= %(window_s)s)
 )
"""


@dataclass(frozen=True)
class BuildStats:
    raw_rows: int
    upserted: int
    duplicate_groups: int
    non_canonical: int


def raw_sources(conn: psycopg.Connection[Any]) -> list[str]:
    rows = conn.execute(
        """SELECT table_schema FROM information_schema.tables
           WHERE table_schema LIKE 'raw\\_%%' AND table_schema NOT LIKE '%%\\_staging'
             AND table_name = 'jobs'
           ORDER BY 1"""
    ).fetchall()
    return [r[0].removeprefix("raw_") for r in rows]


def iter_raw(
    conn: psycopg.Connection[Any], source: str, since: datetime | None, until: datetime | None
) -> Iterator[dict[str, Any]]:
    # Schema name comes from information_schema, not from user input.
    sql = f"""SELECT source_item_id, url, title, company, location_raw, is_remote, tags,
                     salary_min, salary_max, salary_currency, salary_period, published_at,
                     description_raw, text_completeness, fetched_at
              FROM raw_{source}.jobs
              WHERE (%(since)s::timestamptz IS NULL OR published_at >= %(since)s)
                AND (%(until)s::timestamptz IS NULL OR published_at < %(until)s)"""  # noqa: S608
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql.encode(), {"since": since, "until": until})
        yield from cur


def transform(source: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Pure function raw row → core row (no IO), unit-tested."""
    title = redact(clean_inline(raw["title"]) or "")
    description = redact(html_to_text(raw.get("description_raw")))
    return {
        "vacancy_id": vacancy_id(source, raw["source_item_id"]),
        "source": source,
        "source_item_id": raw["source_item_id"],
        "source_url": raw["url"],
        "title": title,
        "company": clean_inline(raw.get("company")),
        "location_raw": raw.get("location_raw"),
        "region": "UA" if source in UA_SOURCES else "EU_REMOTE",
        "is_remote": raw.get("is_remote"),
        "source_tags": Jsonb(raw.get("tags") or []),
        "salary_min": raw.get("salary_min"),
        "salary_max": raw.get("salary_max"),
        "salary_currency": raw.get("salary_currency"),
        "salary_period": raw.get("salary_period"),
        "published_at": raw["published_at"],
        "seen_at": raw.get("fetched_at") or datetime.now(UTC),
        "description_clean": description,
        "text_completeness": raw.get("text_completeness") or "full",
        "lang": detect_lang(f"{title}\n{description}"),
        "content_hash": content_hash(title, description),
        "dedup_key": dedup_key(clean_inline(raw.get("company")), title),
    }


def recompute_duplicates(
    conn: psycopg.Connection[Any],
    threshold: float = DEFAULT_SIMILARITY,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> tuple[int, int]:
    conn.execute("SELECT set_limit(%s::real)", (threshold,))
    first_seen = dict(
        conn.execute("SELECT vacancy_id, first_seen_at FROM core.vacancies").fetchall()
    )
    pairs = conn.execute(
        PAIRS_SQL.encode(), {"threshold": threshold, "window_s": window_days * 86400}
    ).fetchall()
    groups = group_duplicates(first_seen, [(a, b) for a, b in pairs])
    with conn.cursor() as cur:
        cur.executemany(
            """UPDATE core.vacancies SET dup_group_id = %s, is_canonical = %s
               WHERE vacancy_id = %s
                 AND (dup_group_id IS DISTINCT FROM %s OR is_canonical IS DISTINCT FROM %s)""",
            [(g, c, vid, g, c) for vid, (g, c) in groups.items()],
        )
    multi = {g for g, c in groups.values() if not c}
    return len(multi), sum(1 for _, c in groups.values() if not c)


def build_core(
    database_url: str | None = None,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    sources: list[str] | None = None,
) -> BuildStats:
    url = database_url or get_settings().database_url
    raw_count = 0
    upserted = 0
    with psycopg.connect(url) as conn:
        for source in sources or raw_sources(conn):
            batch = [transform(source, r) for r in iter_raw(conn, source, since, until)]
            raw_count += len(batch)
            if batch:
                with conn.cursor() as cur:
                    cur.executemany(UPSERT_SQL.encode(), batch)
                upserted += len(batch)
            log.info("core_source_built", source=source, rows=len(batch))
        groups, non_canonical = recompute_duplicates(conn)
    stats = BuildStats(raw_count, upserted, groups, non_canonical)
    log.info("core_built", **stats.__dict__)
    return stats


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build core.vacancies from raw tables")
    parser.add_argument("--since", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    parser.add_argument("--until", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    build_core(since=args.since, until=args.until)


if __name__ == "__main__":
    main()
