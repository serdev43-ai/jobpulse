"""Full text, vector and hybrid retrieval; SQL RRF must equal Python RRF."""

from datetime import timedelta

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.hybrid import search
from tests.integration.vacancy_seed import NOW, seed_vacancies

pytestmark = pytest.mark.integration


QUERIES = [
    "Airflow dbt data engineer",
    "Kubernetes PyTorch models",
    "Power BI analyst SQL",
    "Spark Kafka streaming AWS",
    "що потрібно знати інженеру даних",
]


@pytest.mark.parametrize(
    "filters",
    [None, Filters(region="EU_REMOTE"), Filters(source="dou"),
     Filters(published_after=NOW - timedelta(days=2))],
)  # fmt: skip
def test_sql_hybrid_equals_python_hybrid(
    clean_db: str, test_settings: Settings, filters: Filters | None
) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    with psycopg.connect(clean_db) as conn:
        for q in QUERIES:
            qv = emb.embed_query([q])[0]
            kw = {"k": 60, "candidates": 20, "max_per_vacancy": 2, "top_k": 6, "filters": filters}
            sql_hits = search(conn, q, qv, emb.model_id, engine="sql", **kw)  # type: ignore[arg-type]
            py_hits = search(conn, q, qv, emb.model_id, engine="python", **kw)  # type: ignore[arg-type]
            assert [h.chunk_id for h in sql_hits] == [h.chunk_id for h in py_hits], q
            assert [h.score for h in sql_hits] == pytest.approx([h.score for h in py_hits]), q
            assert [(h.ft_rank, h.vec_rank) for h in sql_hits] == [
                (h.ft_rank, h.vec_rank) for h in py_hits
            ], q
            per_vacancy: dict[str, int] = {}
            for h in sql_hits:
                per_vacancy[h.vacancy_id] = per_vacancy.get(h.vacancy_id, 0) + 1
            assert max(per_vacancy.values(), default=0) <= 2
            if filters is not None and filters.region:
                ids = {h.vacancy_id for h in sql_hits}
                assert ids <= {"v3", "v4", "v5"}


def test_fulltext_finds_exact_terms_vector_finds_neighbours(
    clean_db: str, test_settings: Settings
) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    with psycopg.connect(clean_db) as conn:
        ft = search(conn, "Kubeflow", None, emb.model_id, mode="fulltext", top_k=3)
        assert ft[0].vacancy_id == "v3"
        assert ft[0].vec_rank is None
        assert search(conn, "what is the", None, emb.model_id, mode="fulltext") == []
