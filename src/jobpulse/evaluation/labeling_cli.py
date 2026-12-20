"""Labelling CLI for the extraction golden set.

    python -m jobpulse.evaluation.labeling_cli sample --n 50     # stratified sample → jsonl
    python -m jobpulse.evaluation.labeling_cli label             # label unlabelled items
    python -m jobpulse.evaluation.labeling_cli status

`sample` picks canonical vacancies stratified by (source, language, has salary) with a fixed
order (sha256 of vacancy_id), so re-sampling is reproducible. `label` shows the redacted text
and, if available, a suggestion from an existing extraction; every field is shown with the
suggestion as default — press Enter to accept, type to change — and the item is stored only
after an explicit "y" confirmation (labeled_by="human", confirmed_at). Items that already carry
an assistant label are offered for review with that label as the default, so a pass over the
file upgrades them to human labels one by one.
"""

from __future__ import annotations

import argparse
import hashlib
import textwrap
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

from jobpulse.config import get_settings
from jobpulse.evaluation.labels import LABELS_PATH, confirmed, gold, read_labels, write_labels
from jobpulse.extraction.schema import (
    Currency,
    Domain,
    EnglishLevel,
    RemotePolicy,
    SalaryPeriod,
    Seniority,
    VacancyExtractionV1,
)

ENUMS: dict[str, list[str]] = {
    "seniority": [e.value for e in Seniority],
    "english_level": [e.value for e in EnglishLevel],
    "remote_policy": [e.value for e in RemotePolicy],
    "domain": [e.value for e in Domain],
    "salary_currency": ["", *[e.value for e in Currency]],
    "salary_period": ["", *[e.value for e in SalaryPeriod]],
}


def _stratified(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    strata: dict[tuple[str, str, bool], list[dict[str, Any]]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: hashlib.sha256(r["vacancy_id"].encode()).hexdigest()):
        strata[(r["source"], r["lang"], r["has_salary"])].append(r)
    picked: list[dict[str, Any]] = []
    queues = [strata[k] for k in sorted(strata)]
    while len(picked) < n and any(queues):
        for q in queues:
            if q and len(picked) < n:
                picked.append(q.pop(0))
    return picked


def cmd_sample(n: int) -> None:
    existing = read_labels()
    if gold(existing):
        raise SystemExit("labels already exist; refusing to overwrite (delete the file first)")
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        rows = conn.execute(
            """SELECT vacancy_id, content_hash, source, lang, title,
                      (source_salary_min IS NOT NULL OR source_salary_max IS NOT NULL
                       OR description_clean ~* '(\\$|€|£|грн|usd|eur|uah)\\s?\\d') AS has_salary
               FROM core.vacancies WHERE is_canonical AND archived_at IS NULL"""
        ).fetchall()
    items = [
        {**r, "label": None, "labeled_by": None, "confirmed_at": None} for r in _stratified(rows, n)
    ]
    write_labels(items)
    print(f"wrote {len(items)} items to {LABELS_PATH}")


def _ask(field: str, default: str) -> str:
    choices = ENUMS.get(field)
    hint = f" [{'/'.join(c or '-' for c in choices)}]" if choices else ""
    while True:
        value = input(f"  {field}{hint} ({default or '-'}): ").strip()
        value = default if value == "" else ("" if value == "-" else value)
        if choices is None or value in choices:
            return value
        print(f"    must be one of {choices}")


def _suggestion(conn: psycopg.Connection[Any], item: dict[str, Any]) -> dict[str, Any]:
    row = conn.execute(
        """SELECT payload FROM core.extractions WHERE vacancy_id = %s AND content_hash = %s
           AND status = 'ok' ORDER BY (model_id = 'rules-baseline'), extracted_at DESC LIMIT 1""",
        (item["vacancy_id"], item["content_hash"]),
    ).fetchone()
    return dict(row["payload"]) if row else {}


def cmd_label() -> None:
    items = read_labels()
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        for i, item in enumerate(items):
            if item.get("labeled_by") == "human" and item.get("confirmed_at"):
                continue
            v = conn.execute(
                "SELECT title, company, location_raw, description_clean FROM core.vacancies WHERE vacancy_id = %s",
                (item["vacancy_id"],),
            ).fetchone()
            if v is None:
                print(f"skip {item['vacancy_id']}: not in DB")
                continue
            print("\n" + "=" * 100)
            print(
                f"[{i + 1}/{len(items)}] {v['title']} — {v['company'] or '?'} ({v['location_raw'] or ''})"
            )
            print(textwrap.indent(v["description_clean"][:6000], "  "))
            sug = item["label"] if item.get("label") else _suggestion(conn, item)
            label: dict[str, Any] = {"remote_regions": list(sug.get("remote_regions") or [])}
            for f in ("seniority", "english_level", "remote_policy", "domain"):
                label[f] = _ask(f, str(sug.get(f) or "unknown"))
            for f in ("salary_min", "salary_max", "years_experience_min"):
                raw = _ask(f, "" if sug.get(f) is None else str(sug[f]))
                label[f] = int(raw) if raw else None
            for f in ("salary_currency", "salary_period"):
                label[f] = _ask(f, str(sug.get(f) or "")) or None
            skills = input(
                f"  skills, comma-separated ({', '.join(sug.get('skills', []))}): "
            ).strip()
            label["skills"] = [
                s.strip()
                for s in (skills or ", ".join(sug.get("skills", []))).split(",")
                if s.strip()
            ]
            try:
                VacancyExtractionV1.model_validate(label)
            except ValueError as exc:
                print(f"  invalid label: {exc}\n  item skipped, run again to redo it")
                continue
            if input("  confirm this label? [y/N] ").strip().lower() != "y":
                continue
            item.update(label=label, labeled_by="human", confirmed_at=datetime.now(UTC).isoformat())
            write_labels(items)  # save after every item
    print(f"confirmed: {len(confirmed(items))}/{len(items)}")


def cmd_status() -> None:
    items = read_labels()
    print(
        f"{len(confirmed(items))}/{len(items)} human-confirmed, "
        f"{len(gold(items)) - len(confirmed(items))} assistant-labelled in {LABELS_PATH}"
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--n", type=int, default=50)
    sub.add_parser("label")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.cmd == "sample":
        cmd_sample(args.n)
    elif args.cmd == "label":
        cmd_label()
    else:
        cmd_status()


if __name__ == "__main__":
    main()
