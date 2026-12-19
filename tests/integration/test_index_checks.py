"""Chunk / embedding checks catch crafted bad rows."""

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.chunking import CHUNKER_VERSION
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.orchestration import checks
from tests.integration.vacancy_seed import seed_vacancies

pytestmark = pytest.mark.integration


def test_index_checks_pass_then_catch_bad_rows(clean_db: str, test_settings: Settings) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    with psycopg.connect(clean_db) as conn:
        assert checks.chunk_coverage(conn, CHUNKER_VERSION).passed
        assert checks.chunk_pii(conn).passed
        assert checks.embedding_coverage(conn, emb.model_id).passed
        assert checks.embedding_norms(conn).passed

        conn.execute("DELETE FROM core.chunks WHERE vacancy_id = 'v2'")
        conn.execute(
            "UPDATE core.chunks SET text = text || ' write to jane.doe@example.com' "
            "WHERE vacancy_id = 'v1' AND kind = 'card'"
        )
        conn.execute(
            """UPDATE core.chunks SET embedding = (
                   SELECT ('[' || string_agg('0.5', ',') || ']')::vector FROM generate_series(1, 1024))
               WHERE vacancy_id = 'v3'"""
        )
        conn.execute(
            "UPDATE core.chunks SET embedding = NULL, embed_model_id = NULL WHERE vacancy_id = 'v4'"
        )
        cov = checks.chunk_coverage(conn, CHUNKER_VERSION)
        assert not cov.passed
        assert cov.metadata["vacancies_without_chunks"] == 1
        assert not checks.chunk_pii(conn).passed
        assert not checks.embedding_coverage(conn, emb.model_id).passed
        assert not checks.embedding_norms(conn).passed
        assert not checks.embedding_coverage(conn, "another-model").passed


def test_dagster_index_assets_materialize_with_checks(
    clean_db: str, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dagster as dg

    from jobpulse.orchestration import resources
    from jobpulse.orchestration.embeddings import vacancy_chunks, vacancy_embeddings

    seed_vacancies(clean_db)
    settings = test_settings.model_copy(update={"embed_provider": "hashing"})
    monkeypatch.setattr(resources, "get_settings", lambda: settings)
    result = dg.materialize(
        [vacancy_chunks, vacancy_embeddings],
        resources={"postgres": resources.PostgresResource(database_url=clean_db)},
    )
    assert result.success
    evaluations = {e.check_name: e.passed for e in result.get_asset_check_evaluations()}
    assert evaluations == {
        "every_vacancy_chunked": True,
        "no_pii_in_chunks": True,
        "all_chunks_embedded": True,
        "unit_norm_vectors": True,
    }
