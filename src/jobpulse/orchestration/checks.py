"""Data-quality checks as plain functions over a psycopg connection.

Dagster assets call these and turn the outcome into AssetCheckResults; keeping them free of
Dagster makes them unit-testable against the test database with crafted bad rows.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import psycopg

from jobpulse.clean.pii import contains_pii

MetadataValue = int | float | str


@dataclass(frozen=True)
class CheckOutcome:
    passed: bool
    description: str
    metadata: dict[str, MetadataValue] = field(default_factory=dict)


def _one(conn: psycopg.Connection[Any], query: str, params: Any = None) -> Any:
    row = conn.execute(query.encode(), params).fetchone()
    if row is None:  # aggregates always return a row
        raise RuntimeError("query returned no row")
    return row[0]


def duplicate_vacancy_ids(conn: psycopg.Connection[Any]) -> CheckOutcome:
    dup_ids = _one(conn, "SELECT count(*) - count(DISTINCT vacancy_id) FROM core.vacancies")
    dup_items = _one(
        conn,
        "SELECT count(*) - count(DISTINCT (source, source_item_id)) FROM core.vacancies",
    )
    return CheckOutcome(
        dup_ids == 0 and dup_items == 0,
        "vacancy_id and (source, source_item_id) are unique",
        {"duplicate_vacancy_ids": dup_ids, "duplicate_source_items": dup_items},
    )


def pii_in_window(conn: psycopg.Connection[Any], since: datetime, until: datetime) -> CheckOutcome:
    """Runs the redactor again: if it would still change a stored text, PII leaked into core."""
    rows = conn.execute(
        """SELECT vacancy_id, title, company, description_clean FROM core.vacancies
           WHERE published_at >= %s AND published_at < %s""",
        (since, until),
    ).fetchall()
    leaked = [r[0] for r in rows if any(contains_pii(t) for t in r[1:])]
    return CheckOutcome(
        not leaked,
        "no e-mails, phones, handles or labelled names in core text",
        {
            "rows_checked": len(rows),
            "rows_with_pii": len(leaked),
            "example_vacancy_ids": ", ".join(leaked[:5]),
        },
    )


def sources_nonempty(
    conn: psycopg.Connection[Any], since: datetime, until: datetime
) -> CheckOutcome:
    rows = conn.execute(
        """SELECT source, count(*) FROM core.vacancies
           WHERE published_at >= %s AND published_at < %s GROUP BY source ORDER BY source""",
        (since, until),
    ).fetchall()
    counts: dict[str, MetadataValue] = {f"rows_{s}": int(n) for s, n in rows}
    return CheckOutcome(
        sum(int(v) for v in counts.values()) > 0,
        "at least one source has vacancies in the window",
        counts,
    )


def volume_anomaly(
    conn: psycopg.Connection[Any],
    since: datetime,
    until: datetime,
    trailing_days: int = 14,
    sigmas: float = 3.0,
    min_history_days: int = 7,
) -> CheckOutcome:
    """Vacancies per day in the window vs the trailing `trailing_days` days (z-score)."""
    days = max((until - since) / timedelta(days=1), 1.0)
    current = _one(
        conn,
        "SELECT count(*) FROM core.vacancies WHERE published_at >= %s AND published_at < %s",
        (since, until),
    )
    history = [
        int(n)
        for (n,) in conn.execute(
            """SELECT count(v.vacancy_id)
               FROM generate_series(%s::timestamptz - make_interval(days => %s),
                                    %s::timestamptz - interval '1 day', interval '1 day') d
               LEFT JOIN core.vacancies v
                 ON v.published_at >= d AND v.published_at < d + interval '1 day'
               GROUP BY d ORDER BY d""",
            (since, trailing_days, since),
        ).fetchall()
    ]
    per_day = current / days
    meta: dict[str, MetadataValue] = {"rows_in_window": current, "rows_per_day": round(per_day, 2)}
    active = [n for n in history if n > 0]
    if len(active) < min_history_days:
        meta["history_days_with_data"] = len(active)
        return CheckOutcome(True, "not enough history for an anomaly test", meta)
    mean = statistics.fmean(history)
    std = statistics.pstdev(history) or 1.0
    z = (per_day - mean) / std
    meta |= {"trailing_mean": round(mean, 2), "trailing_std": round(std, 2), "z_score": round(z, 2)}
    return CheckOutcome(abs(z) <= sigmas, f"daily volume within {sigmas}σ of trailing mean", meta)


def extraction_quality(
    conn: psycopg.Connection[Any],
    since: datetime,
    until: datetime,
    prompt_version: str,
    model_id: str,
) -> tuple[CheckOutcome, CheckOutcome, CheckOutcome]:
    """(validation failure rate < 10%, unmapped skill rate < 15%, versions present)."""
    window = """FROM core.extractions e JOIN core.vacancies v USING (vacancy_id)
                WHERE v.published_at >= %(since)s AND v.published_at < %(until)s
                  AND e.prompt_version = %(pv)s AND e.model_id = %(model)s"""
    params = {"since": since, "until": until, "pv": prompt_version, "model": model_id}
    total, invalid = conn.execute(
        f"SELECT count(*), count(*) FILTER (WHERE e.status = 'invalid') {window}".encode(), params
    ).fetchone() or (0, 0)
    skills, unmapped = conn.execute(
        b"""SELECT count(*), count(*) FILTER (WHERE s.skill_id IS NULL)
            FROM core.extraction_skills s
            JOIN core.vacancies v USING (vacancy_id)
            WHERE v.published_at >= %(since)s AND v.published_at < %(until)s
              AND s.prompt_version = %(pv)s AND s.model_id = %(model)s""",
        params,
    ).fetchone() or (0, 0)
    missing = _one(
        conn,
        """SELECT count(*) FROM core.extractions e JOIN core.vacancies v USING (vacancy_id)
            WHERE v.published_at >= %(since)s AND v.published_at < %(until)s
              AND (coalesce(e.prompt_version, '') = '' OR coalesce(e.model_id, '') = '')""",
        params,
    )
    fail_rate = invalid / total if total else 0.0
    unmapped_rate = unmapped / skills if skills else 0.0
    return (
        CheckOutcome(fail_rate < 0.10, "validation failure rate < 10%",
                     {"extractions": total, "invalid": invalid, "failure_rate": round(fail_rate, 4)}),
        CheckOutcome(unmapped_rate < 0.15, "unmapped skill rate < 15%",
                     {"skills": skills, "unmapped": unmapped, "unmapped_rate": round(unmapped_rate, 4)}),
        CheckOutcome(missing == 0, "every extraction has prompt_version and model_id",
                     {"rows_missing_version": missing}),
    )  # fmt: skip


# --------------------------------------------------------------------------------------------
# chunks / embeddings (Phase 6)
# --------------------------------------------------------------------------------------------
def chunk_coverage(conn: psycopg.Connection[Any], chunker_version: str) -> CheckOutcome:
    """Every canonical, live vacancy has chunks of the current chunker version and nothing else."""
    missing = _one(
        conn,
        """SELECT count(*) FROM core.vacancies v
           WHERE v.is_canonical AND v.archived_at IS NULL
             AND NOT EXISTS (SELECT 1 FROM core.chunks c
                             WHERE c.vacancy_id = v.vacancy_id AND c.chunker_version = %s)""",
        (chunker_version,),
    )
    stale = _one(
        conn, "SELECT count(*) FROM core.chunks WHERE chunker_version <> %s", (chunker_version,)
    )
    return CheckOutcome(
        missing == 0 and stale == 0,
        f"{missing} vacancies without chunks, {stale} chunks of another chunker version",
        {"vacancies_without_chunks": int(missing), "stale_chunks": int(stale)},
    )


def chunk_pii(conn: psycopg.Connection[Any]) -> CheckOutcome:
    rows = conn.execute(b"SELECT chunk_id, title_line, text FROM core.chunks").fetchall()
    leaks = [r[0] for r in rows if contains_pii(r[1]) or contains_pii(r[2])]
    return CheckOutcome(
        not leaks,
        f"{len(leaks)} of {len(rows)} chunks contain PII patterns",
        {"chunks_checked": len(rows), "chunks_with_pii": len(leaks)},
    )


def embedding_coverage(conn: psycopg.Connection[Any], model_id: str) -> CheckOutcome:
    total, done = conn.execute(
        b"SELECT count(*), count(*) FILTER (WHERE embed_model_id = %s) FROM core.chunks",
        (model_id,),
    ).fetchone() or (0, 0)
    return CheckOutcome(
        total > 0 and total == done,
        f"{done}/{total} chunks embedded with {model_id}",
        {"chunks": int(total), "embedded": int(done), "embed_model_id": model_id},
    )


def embedding_norms(conn: psycopg.Connection[Any], tolerance: float = 1e-3) -> CheckOutcome:
    """bge-m3 vectors are stored L2-normalised; a drift means a pipeline bug (or a new model)."""
    bad = _one(
        conn,
        """SELECT count(*) FROM core.chunks
           WHERE embedding IS NOT NULL
             AND abs(vector_norm(embedding) - 1) > %s""",
        (tolerance,),
    )
    return CheckOutcome(
        bad == 0, f"{bad} embeddings with |norm - 1| > {tolerance}", {"bad_norms": int(bad)}
    )
