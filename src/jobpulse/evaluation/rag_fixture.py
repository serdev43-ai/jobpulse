"""CI fixture for retrieval evaluation: ~60 vacancies + precomputed bge-m3 vectors.

    python -m jobpulse.evaluation.rag_fixture build   # from the dev DB, needs the bge-m3 model
    (loading happens inside retrieval_eval --fixture)

What is committed (evaluation/fixtures/rag/), and why it is allowed to be public:
- vacancies.jsonl: title, company, URL, source, region, date and a snippet of at most 300
  characters of the (already PII-redacted) description, plus our own extraction fields
  (seniority, remote policy, skills). Never a full description — same rule as the demo DB.
- embeddings.npz: float16 bge-m3 vectors keyed by sha256 of the exact embedded text (chunks
  and questions), so CI runs the real retrieval code without downloading a 2.3 GB model.
- golden.jsonl: 10 questions; relevance re-derived on the fixture text with the same rules
  as the full golden set.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
from psycopg.rows import dict_row

from jobpulse.clean.dedup import dedup_key
from jobpulse.clean.hashing import sha256_hex
from jobpulse.clean.pii import contains_pii
from jobpulse.config import get_settings
from jobpulse.embeddings.chunking import VacancyDoc, chunk_vacancy
from jobpulse.embeddings.embedder import BgeM3OnnxEmbedder, text_key
from jobpulse.logging import get_logger

log = get_logger(__name__)

FIXTURE_DIR = Path("evaluation/fixtures/rag")
GOLDEN_FULL = Path("evaluation/golden/rag_golden.jsonl")
SNIPPET_CHARS = 300
N_VACANCIES = 60
PER_QUESTION = 4
FIXTURE_QUESTIONS = ["q01", "q03", "q04", "q08", "q10", "q11", "q13", "q16", "q19", "q22"]
SEED = 20261219

SOURCE_SQL = """
SELECT v.vacancy_id, v.source, v.source_url, v.title, v.company, v.region, v.lang,
       v.published_at, v.description_clean,
       coalesce(f.seniority, 'unknown') AS seniority,
       coalesce(f.remote_policy, 'unknown') AS remote_policy,
       coalesce(array_agg(d.canonical_name ORDER BY d.canonical_name)
                FILTER (WHERE d.skill_id IS NOT NULL), '{}') AS skills
FROM core.vacancies v
LEFT JOIN analytics.fct_vacancy f ON f.vacancy_id = v.vacancy_id
LEFT JOIN analytics.int_vacancy_skills s ON s.vacancy_id = v.vacancy_id
LEFT JOIN analytics.dim_skill d ON d.skill_id = s.skill_id
WHERE v.is_canonical AND v.archived_at IS NULL
GROUP BY v.vacancy_id, f.seniority, f.remote_policy
ORDER BY v.vacancy_id
"""


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )


def snippet_around(text: str, regex: str | None, limit: int = SNIPPET_CHARS) -> str:
    """≤ limit chars, centred on the first match of `regex` (or the start), cut at spaces."""
    flat = " ".join(text.split())
    start = 0
    if regex:
        m = re.search(_py_regex(regex), flat, flags=re.I)
        if m:
            start = max(0, m.start() - limit // 3)
    piece = flat[start : start + limit]
    if start > 0 and " " in piece:
        piece = piece.split(" ", 1)[1]
    if start + limit < len(flat) and " " in piece:
        piece = piece.rsplit(" ", 1)[0]
    return piece[:limit]


def _py_regex(pg_regex: str) -> str:
    """Postgres word boundaries \\m / \\M → Python \\b."""
    return pg_regex.replace(r"\m", r"\b").replace(r"\M", r"\b")


def rule_matches(rule: dict[str, Any], row: dict[str, Any]) -> bool:
    text = row["title"] if rule["scope"] == "title" else f"{row['title']} {row['snippet']}"
    if rule.get("region") and row["region"] != rule["region"]:
        return False
    return re.search(_py_regex(rule["regex"]), text, flags=re.I) is not None


def to_doc(row: dict[str, Any]) -> VacancyDoc:
    return VacancyDoc(
        vacancy_id=row["vacancy_id"],
        content_hash=sha256_hex(row["snippet"]),
        title=row["title"],
        company=row["company"],
        region=row["region"],
        published_at=datetime.fromisoformat(row["published_at"]),
        description=row["snippet"],
        seniority=row["seniority"],
        remote_policy=row["remote_policy"],
        skills=tuple(row["skills"]),
        salary=None,
    )


def build(database_url: str | None = None) -> None:
    s = get_settings()
    golden = {g["id"]: g for g in read_jsonl(GOLDEN_FULL)}
    with (
        psycopg.connect(database_url or s.database_url) as conn,
        conn.cursor(row_factory=dict_row) as cur,
    ):
        rows = {r["vacancy_id"]: r for r in cur.execute(SOURCE_SQL.encode())}
    rng = random.Random(SEED)  # noqa: S311 (sampling, not crypto)
    chosen: dict[str, str | None] = {}  # vacancy_id → regex the snippet is centred on
    for qid in FIXTURE_QUESTIONS:
        rel = [v for v in golden[qid]["relevant_vacancy_ids"] if v in rows and v not in chosen]
        for vid in rng.sample(rel, min(PER_QUESTION, len(rel))):
            chosen[vid] = golden[qid]["relevance_rule"]["regex"]
    others = sorted(set(rows) - set(chosen))
    for vid in rng.sample(others, max(0, N_VACANCIES - len(chosen))):
        chosen[vid] = None

    vacancies: list[dict[str, Any]] = []
    for vid, regex in sorted(chosen.items()):
        r = rows[vid]
        snip = snippet_around(r["description_clean"], regex)
        if contains_pii(snip) or contains_pii(r["title"]):
            log.warning("fixture_skip_pii", vacancy_id=vid)
            continue
        vacancies.append(
            {
                "vacancy_id": vid, "source": r["source"], "source_url": r["source_url"],
                "title": r["title"], "company": r["company"], "region": r["region"], "lang": r["lang"],
                "published_at": r["published_at"].isoformat(), "snippet": snip,
                "seniority": r["seniority"], "remote_policy": r["remote_policy"],
                "skills": list(r["skills"]),
            }
        )  # fmt: skip

    fixture_golden: list[dict[str, Any]] = []
    for qid in FIXTURE_QUESTIONS:
        g = golden[qid]
        relevant = [v["vacancy_id"] for v in vacancies if rule_matches(g["relevance_rule"], v)]
        fixture_golden.append({**g, "relevant_vacancy_ids": relevant})

    embedder = BgeM3OnnxEmbedder(s.embed_cache_dir, local_only=True)
    texts = [c.embed_text for v in vacancies for c in chunk_vacancy(to_doc(v))]
    texts += [g["question"] for g in fixture_golden]
    vectors = embedder.embed(texts)
    arrays = {text_key(t): v.astype(np.float16) for t, v in zip(texts, vectors, strict=True)}

    write_jsonl(FIXTURE_DIR / "vacancies.jsonl", vacancies)
    write_jsonl(FIXTURE_DIR / "golden.jsonl", fixture_golden)
    np.savez_compressed(FIXTURE_DIR / "embeddings.npz", **arrays)
    (FIXTURE_DIR / "meta.json").write_text(
        json.dumps({"embed_model_id": embedder.model_id, "n_vacancies": len(vacancies),
                    "n_vectors": len(arrays), "snippet_chars": SNIPPET_CHARS}, indent=2) + "\n",
        encoding="utf-8",
    )  # fmt: skip
    log.info("fixture_built", vacancies=len(vacancies), vectors=len(arrays),
             relevant=[len(g["relevant_vacancy_ids"]) for g in fixture_golden])  # fmt: skip


def load_into(conn: psycopg.Connection[Any], vacancies: list[dict[str, Any]]) -> None:
    """Replace core.vacancies / chunks of the eval database with the fixture."""
    conn.execute("TRUNCATE core.chunks, core.embedding_cache")
    conn.execute("TRUNCATE core.vacancies CASCADE")  # dedicated eval database only
    for v in vacancies:
        conn.execute(
            """INSERT INTO core.vacancies (vacancy_id, source, source_item_id, source_url, title,
                   company, region, published_at, first_seen_at, last_seen_at, description_clean,
                   text_completeness, lang, content_hash, dedup_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'summary', %s, %s, %s)""",
            (v["vacancy_id"], v["source"], v["vacancy_id"], v["source_url"], v["title"], v["company"],
             v["region"], v["published_at"], v["published_at"], v["published_at"], v["snippet"],
             v["lang"], sha256_hex(v["snippet"]), dedup_key(v["company"], v["title"])),
        )  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=["build"])
    parser.parse_args(argv)
    build()


if __name__ == "__main__":
    main()
