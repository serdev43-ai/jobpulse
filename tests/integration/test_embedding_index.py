"""Chunk + embed into pgvector: idempotent, cached, pruned (hashing embedder, no model)."""

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from tests.integration.vacancy_seed import seed_vacancies

pytestmark = pytest.mark.integration


def _counts(url: str) -> tuple[int, int, int]:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            """SELECT (SELECT count(*) FROM core.chunks), (SELECT count(embedding) FROM core.chunks),
                      (SELECT count(*) FROM core.embedding_cache)"""
        ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), int(row[2])


def test_index_is_idempotent_and_cached(clean_db: str, test_settings: Settings) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    first = build_index(test_settings, embedder=emb, database_url=clean_db)
    assert first.vacancies == 5
    assert first.embedded == first.chunks > 5  # sections + one card per vacancy
    counts = _counts(clean_db)

    again = build_index(test_settings, embedder=emb, database_url=clean_db)
    assert (again.changed, again.deleted, again.embedded, again.cache_hits) == (0, 0, 0, 0)
    assert _counts(clean_db) == counts

    # re-chunk from scratch: every embedding comes from the cache, none is recomputed
    with psycopg.connect(clean_db) as conn:
        conn.execute("DELETE FROM core.chunks")
    rebuilt = build_index(test_settings, embedder=emb, database_url=clean_db)
    assert rebuilt.cache_hits == first.chunks
    assert rebuilt.embedded == 0
    assert _counts(clean_db) == counts

    # a vacancy that stops being canonical loses its chunks
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE core.vacancies SET is_canonical = false WHERE vacancy_id = 'v5'")
    pruned = build_index(test_settings, embedder=emb, database_url=clean_db)
    assert pruned.deleted > 0
    assert pruned.vacancies == 4


def test_tsv_generated_column_uses_unaccent(clean_db: str, test_settings: Settings) -> None:
    seed_vacancies(clean_db)
    build_index(test_settings, embedder=HashingEmbedder(), database_url=clean_db, chunk_only=True)
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE core.vacancies SET title = 'Café Engineer' WHERE vacancy_id = 'v1'")
        conn.commit()
        build_index(
            test_settings, embedder=HashingEmbedder(), database_url=clean_db, chunk_only=True
        )
        row = conn.execute(
            "SELECT count(*) FROM core.chunks WHERE tsv @@ to_tsquery('simple', 'cafe')"
        ).fetchone()
    assert row is not None
    assert row[0] > 0
