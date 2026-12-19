"""Build core.chunks from canonical vacancies and embed them into pgvector.

    python -m jobpulse.embeddings.index            # chunk + embed (make embed)
    python -m jobpulse.embeddings.index --chunk-only

Idempotent: chunk ids are deterministic, unchanged chunks keep their embedding, embeddings are
cached by (chunk_hash, embed_model_id), and chunks of non-canonical / archived vacancies or of an
older chunker version are deleted.
"""

from __future__ import annotations

import argparse
import time
import uuid
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import psycopg
from psycopg.rows import dict_row

from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.chunking import CHUNKER_VERSION, Chunk, VacancyDoc, chunk_vacancy
from jobpulse.embeddings.embedder import Embedder, Vectors, build_embedder
from jobpulse.logging import bind_context, configure_logging, get_logger

log = get_logger(__name__)

# Seniority / remote / salary / skills come from the dbt marts (current extraction). Before the
# first dbt build they are simply unknown — chunks are still built from core text.
DOCS_WITH_MARTS_SQL = """
SELECT v.vacancy_id, v.content_hash, v.title, v.company, v.region, v.published_at,
       v.description_clean AS description,
       coalesce(f.seniority, 'unknown') AS seniority,
       coalesce(f.remote_policy, 'unknown') AS remote_policy,
       f.salary_min_orig, f.salary_max_orig, f.salary_currency_orig, f.salary_period_orig,
       coalesce(array_agg(d.canonical_name ORDER BY d.canonical_name)
                FILTER (WHERE d.skill_id IS NOT NULL), '{}') AS skills
FROM core.vacancies v
LEFT JOIN analytics.fct_vacancy f ON f.vacancy_id = v.vacancy_id
LEFT JOIN analytics.int_vacancy_skills s ON s.vacancy_id = v.vacancy_id
LEFT JOIN analytics.dim_skill d ON d.skill_id = s.skill_id
WHERE v.is_canonical AND v.archived_at IS NULL
GROUP BY v.vacancy_id, f.seniority, f.remote_policy, f.salary_min_orig, f.salary_max_orig,
         f.salary_currency_orig, f.salary_period_orig
ORDER BY v.vacancy_id
"""

DOCS_CORE_ONLY_SQL = """
SELECT v.vacancy_id, v.content_hash, v.title, v.company, v.region, v.published_at,
       v.description_clean AS description, 'unknown' AS seniority, 'unknown' AS remote_policy,
       NULL AS salary_min_orig, NULL AS salary_max_orig, NULL AS salary_currency_orig,
       NULL AS salary_period_orig, '{}'::text[] AS skills
FROM core.vacancies v
WHERE v.is_canonical AND v.archived_at IS NULL
ORDER BY v.vacancy_id
"""

UPSERT_SQL = """
INSERT INTO core.chunks (chunk_id, vacancy_id, content_hash, chunker_version, chunk_index, kind,
                         section, title_line, text, chunk_hash)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (chunk_id) DO UPDATE SET
    content_hash = EXCLUDED.content_hash,
    kind = EXCLUDED.kind,
    section = EXCLUDED.section,
    title_line = EXCLUDED.title_line,
    text = EXCLUDED.text,
    chunk_hash = EXCLUDED.chunk_hash,
    embedding = NULL,
    embed_model_id = NULL,
    embedded_at = NULL
WHERE core.chunks.chunk_hash IS DISTINCT FROM EXCLUDED.chunk_hash
   OR core.chunks.content_hash IS DISTINCT FROM EXCLUDED.content_hash
"""


@dataclass(frozen=True)
class IndexStats:
    vacancies: int
    chunks: int
    changed: int
    deleted: int
    cache_hits: int
    embedded: int


def to_pgvector(v: Sequence[float] | Vectors) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in v) + "]"


def _salary(row: dict[str, Any]) -> str | None:
    lo, hi, cur = row["salary_min_orig"], row["salary_max_orig"], row["salary_currency_orig"]
    if cur is None or (lo is None and hi is None):
        return None
    amount = (
        f"{lo:.0f}-{hi:.0f}"
        if lo is not None and hi is not None and lo != hi
        else f"{lo or hi:.0f}"
    )
    return f"{amount} {cur}/{row['salary_period_orig'] or 'month'}"


def load_docs(conn: psycopg.Connection[Any]) -> Iterator[VacancyDoc]:
    has_marts = conn.execute("SELECT to_regclass('analytics.fct_vacancy') IS NOT NULL").fetchone()
    query = DOCS_WITH_MARTS_SQL if has_marts and has_marts[0] else DOCS_CORE_ONLY_SQL
    with conn.cursor(row_factory=dict_row) as cur:
        for row in cur.execute(query.encode()):
            yield VacancyDoc(
                vacancy_id=row["vacancy_id"],
                content_hash=row["content_hash"],
                title=row["title"],
                company=row["company"],
                region=row["region"],
                published_at=row["published_at"],
                description=row["description"] or "",
                seniority=row["seniority"],
                remote_policy=row["remote_policy"],
                skills=tuple(row["skills"]),
                salary=_salary(row),
            )


def sync_chunks(
    conn: psycopg.Connection[Any], docs: Iterable[VacancyDoc] | None = None
) -> tuple[int, int, int, int]:
    """Upsert chunks of all canonical vacancies; delete everything else. → (docs, chunks, changed, deleted)."""
    chunks: list[Chunk] = []
    n_docs = 0
    for doc in load_docs(conn) if docs is None else docs:
        n_docs += 1
        chunks.extend(chunk_vacancy(doc))
    with conn.cursor() as cur:
        cur.executemany(
            UPSERT_SQL,
            [
                (
                    c.chunk_id,
                    c.vacancy_id,
                    c.content_hash,
                    c.chunker_version,
                    c.chunk_index,
                    c.kind,
                    c.section,
                    c.title_line,
                    c.text,
                    c.chunk_hash,
                )
                for c in chunks
            ],
        )
        changed = max(cur.rowcount, 0)
        cur.execute(
            "DELETE FROM core.chunks WHERE NOT (chunk_id = ANY(%s))",
            ([c.chunk_id for c in chunks],),
        )
        deleted = cur.rowcount
    return n_docs, len(chunks), changed, deleted


def embed_missing(
    conn: psycopg.Connection[Any], embedder: Embedder, batch_size: int = 64
) -> tuple[int, int]:
    """Fill embeddings for chunks without one (for this model). → (cache_hits, embedded)."""
    model = embedder.model_id
    hits = conn.execute(
        """UPDATE core.chunks c SET embedding = e.embedding, embed_model_id = e.embed_model_id,
                  embedded_at = now()
           FROM core.embedding_cache e
           WHERE e.chunk_hash = c.chunk_hash AND e.embed_model_id = %s
             AND c.embed_model_id IS DISTINCT FROM %s""",
        (model, model),
    ).rowcount
    todo = conn.execute(
        """SELECT DISTINCT ON (chunk_hash) chunk_hash, title_line, text FROM core.chunks
           WHERE embed_model_id IS DISTINCT FROM %s ORDER BY chunk_hash""",
        (model,),
    ).fetchall()
    embedded = 0
    for i in range(0, len(todo), batch_size):
        batch = todo[i : i + batch_size]
        started = time.perf_counter()
        vectors = embedder.embed([f"{t}\n{x}" for _, t, x in batch])
        if vectors.shape[1] != 1024 or not np.all(np.isfinite(vectors)):
            raise ValueError(f"bad embeddings from {model}: shape {vectors.shape}")
        rows = [(h, model, to_pgvector(v)) for (h, _, _), v in zip(batch, vectors, strict=True)]
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO core.embedding_cache (chunk_hash, embed_model_id, embedding)
                   VALUES (%s, %s, %s::vector) ON CONFLICT DO NOTHING""",
                rows,
            )
            cur.executemany(
                """UPDATE core.chunks SET embedding = %s::vector, embed_model_id = %s,
                          embedded_at = now()
                   WHERE chunk_hash = %s AND embed_model_id IS DISTINCT FROM %s""",
                [(vec, model, h, model) for h, _, vec in rows],
            )
        conn.commit()
        embedded += len(batch)
        log.info(
            "embedded_batch",
            n=len(batch),
            done=embedded,
            total=len(todo),
            seconds=round(time.perf_counter() - started, 2),
        )
    return hits, embedded


def build_index(
    settings: Settings | None = None,
    *,
    embedder: Embedder | None = None,
    database_url: str | None = None,
    chunk_only: bool = False,
    docs: Iterable[VacancyDoc] | None = None,
) -> IndexStats:
    """Sync chunks of `docs` (default: canonical vacancies from the DB) and embed what is new."""
    s = settings or get_settings()
    with psycopg.connect(database_url or s.database_url) as conn:
        n_docs, n_chunks, changed, deleted = sync_chunks(conn, docs)
        conn.commit()
        hits = embedded = 0
        if not chunk_only:
            emb = embedder or build_embedder(
                s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
            )
            hits, embedded = embed_missing(conn, emb, batch_size=max(s.embed_batch_size * 4, 16))
            conn.commit()
    stats = IndexStats(n_docs, n_chunks, changed, deleted, hits, embedded)
    log.info("index_built", chunker_version=CHUNKER_VERSION, **stats.__dict__)
    return stats


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--chunk-only", action="store_true")
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    bind_context(run_id=str(uuid.uuid4()))
    build_index(s, chunk_only=args.chunk_only)


if __name__ == "__main__":
    main()
