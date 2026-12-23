"""Extraction accuracy against the labelled golden set (human and/or assistant labels).

    python -m jobpulse.evaluation.extraction_eval

For every (prompt_version, model_id) with ok extractions of the labelled vacancies it reports
per-field accuracy, salary exact / ±10% match and skills micro precision/recall/F1 after
taxonomy normalisation, over all phrases and over taxonomy skills only. Writes evaluation/reports/extraction_<date>.json and the markdown
table between the EXTRACTION markers in docs/evaluation.md. Without confirmed labels it reports
nothing (no made-up numbers).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from jobpulse.config import get_settings
from jobpulse.evaluation.extraction_metrics import (
    CATEGORICAL_FIELDS,
    RAW_PREFIX,
    quote_check,
    score_pairs,
)
from jobpulse.evaluation.labels import gold, read_labels
from jobpulse.extraction.extractor import vacancy_text
from jobpulse.extraction.taxonomy import Taxonomy, load_taxonomy

REPORTS = Path("evaluation/reports")
DOC = Path("docs/evaluation.md")
START, END = "<!-- EXTRACTION:START -->", "<!-- EXTRACTION:END -->"


def _skill_ids(tax: Taxonomy, skills: list[str]) -> set[str]:
    # Unmapped skills count by their normalised text so they still match each other.
    return {tax.match(s).skill_id or f"{RAW_PREFIX}{s.strip().lower()}" for s in skills}


def evidence_quotes(conn: psycopg.Connection[Any]) -> dict[str, dict[str, int]]:
    """Per LLM and prompt, over every extracted vacancy: how many evidence quotes are verbatim."""
    out: dict[str, dict[str, int]] = {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT v.*, e.payload, e.model_id, e.prompt_version
               FROM core.extractions e JOIN core.vacancies v USING (vacancy_id, content_hash)
               WHERE e.status = 'ok' AND e.provider <> 'rules'"""
        )
        for r in cur:
            text = f"{r['title']} {r['company'] or ''} {vacancy_text(r)}"
            found, given = quote_check(r["payload"].get("evidence", {}), text)
            row = out.setdefault(f"{r['model_id']} | {r['prompt_version']}", {"found": 0, "n": 0})
            row["found"] += found
            row["n"] += given
    return dict(sorted(out.items()))


def evaluate(database_url: str | None = None) -> dict[str, Any]:
    s = get_settings()
    labels = gold(read_labels())
    if not labels:
        return {"n_labels": 0, "labeled_by": {}, "results": {}}
    tax = load_taxonomy(s.taxonomy_path, s.taxonomy_fuzzy_threshold)
    by_key = {(i["vacancy_id"], i["content_hash"]): i["label"] for i in labels}
    groups: dict[str, list[Any]] = defaultdict(list)
    with psycopg.connect(database_url or s.database_url) as conn:
        rows = conn.execute(
            """SELECT vacancy_id, content_hash, prompt_version, model_id, payload
               FROM core.extractions WHERE status = 'ok'
                 AND (vacancy_id, content_hash) IN (SELECT * FROM unnest(%s::text[], %s::text[]))""",
            ([k[0] for k in by_key], [k[1] for k in by_key]),
        ).fetchall()
        evidence = evidence_quotes(conn)
    for vid, ch, pv, model, payload in rows:
        ref = by_key[(vid, ch)]
        groups[f"{model} | {pv}"].append(
            (
                payload,
                ref,
                _skill_ids(tax, payload.get("skills", [])),
                _skill_ids(tax, ref["skills"]),
            )
        )
    return {
        "n_labels": len(labels),
        "labeled_by": dict(Counter(i["labeled_by"] for i in labels)),
        "results": {k: score_pairs(v) for k, v in sorted(groups.items())},
        "evidence_quotes": evidence,
    }


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.0%}"


def to_markdown(report: dict[str, Any]) -> str:
    if not report["results"]:
        return "TBD — no labels yet (`make label`)."
    head = [
        "model \\| prompt",
        "n",
        *CATEGORICAL_FIELDS,
        "salary exact",
        "salary ±10%",
        "skills P",
        "skills R",
        "skills F1",
        "taxonomy skills P / R / F1",
    ]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for key, r in report["results"].items():
        acc = r["accuracy"]
        sk, tx = r["skills"], r["skills_taxonomy"]
        cells = [key.replace("|", "\\|"), str(r["n"]), *(_pct(acc[f]) for f in CATEGORICAL_FIELDS),
                 _pct(r["salary_exact"]), _pct(r["salary_within_10pct"]),
                 _pct(sk["precision"]), _pct(sk["recall"]), _pct(sk["f1"]),
                 f"{_pct(tx['precision'])} / {_pct(tx['recall'])} / {_pct(tx['f1'])}"]  # fmt: skip
        lines.append("| " + " | ".join(cells) + " |")
    for key, q in report.get("evidence_quotes", {}).items():
        lines.append(
            f"\nEvidence quotes found word for word in the vacancy, {key}: "
            f"{q['found']} of {q['n']} ({_pct(q['found'] / q['n'] if q['n'] else None)})."
        )
    who = ", ".join(f"{k}: {v}" for k, v in sorted(report.get("labeled_by", {}).items()))
    lines.append(
        f"\nLabelled vacancies: {report['n_labels']} ({who}). Generated {report['generated_at']}."
    )
    if report.get("labeled_by", {}).get("assistant"):
        lines.append(
            "Assistant labels were written by an AI model from the redacted text, without "
            "looking at extractor output; they are not yet reviewed by the owner."
        )
    return "\n".join(lines)


def update_doc(markdown: str, path: Path = DOC) -> None:
    text = path.read_text(encoding="utf-8")
    if START in text and END in text:
        pre, rest = text.split(START, 1)
        _, post = rest.split(END, 1)
        path.write_text(f"{pre}{START}\n{markdown}\n{END}{post}", encoding="utf-8")


def main() -> None:
    report = evaluate()
    report["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    md = to_markdown(report)
    if report["results"]:
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"extraction_{datetime.now(UTC):%Y-%m-%d}.json"
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        update_doc(md)
    print(md)


if __name__ == "__main__":
    main()
