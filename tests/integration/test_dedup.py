from datetime import UTC, datetime

import psycopg
import pytest

from jobpulse.clean.build_core import recompute_duplicates
from jobpulse.clean.dedup import dedup_key

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 17, tzinfo=UTC)


def _insert(
    conn: psycopg.Connection, vid: str, source: str, company: str | None, title: str, h: str
) -> None:
    conn.execute(
        """INSERT INTO core.vacancies (vacancy_id, source, source_item_id, source_url, title, company,
               region, published_at, first_seen_at, last_seen_at, description_clean,
               text_completeness, lang, content_hash, dedup_key)
           VALUES (%s, %s, %s, 'https://example.org', %s, %s, 'EU_REMOTE', %s, %s, %s, '', 'full',
                   'en', %s, %s)""",
        (vid, source, vid, title, company, NOW, NOW, NOW, h, dedup_key(company, title)),
    )


def test_same_source_country_reposts_merge_but_anonymous_titles_do_not(clean_db: str) -> None:
    with psycopg.connect(clean_db) as conn:
        for i, country in enumerate(["Germany", "Spain", "Ireland"]):
            _insert(conn, f"g{i}", "himalayas", "Grafana Labs",
                    f"Staff Machine Learning Engineer - AI Models | {country} | Remote", f"h{i}")  # fmt: skip
        # djinni has no company: equal titles are different employers
        _insert(conn, "d1", "djinni", None, "Senior Data Engineer", "x1")
        _insert(conn, "d2", "djinni", None, "Senior Data Engineer", "x2")
        groups, non_canonical = recompute_duplicates(conn)
        rows = dict(conn.execute("SELECT vacancy_id, is_canonical FROM core.vacancies").fetchall())
    assert groups == 1
    assert non_canonical == 2
    assert sum(rows[f"g{i}"] for i in range(3)) == 1
    assert rows["d1"]
    assert rows["d2"]
