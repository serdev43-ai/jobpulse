"""RAG answers: citation post-check, llm_calls logging, extractive fallback."""

from datetime import date

import psycopg
import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.extraction.providers.fake import FakeProvider
from jobpulse.retrieval.rag import SkillCount, Stats, ask
from tests.integration.vacancy_seed import seed_vacancies

pytestmark = pytest.mark.integration


def test_ask_logs_calls_and_strips_invalid_citations(
    clean_db: str, test_settings: Settings
) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    fake = FakeProvider(["Acme needs Airflow and dbt [1]. Unknown claim [42]."])
    answer = ask("Airflow dbt data engineer", settings=test_settings, embedder=emb,
                 provider=fake, database_url=clean_db, run_id="test-run")  # fmt: skip
    assert answer.answer == "Acme needs Airflow and dbt [1]. Unknown claim."
    assert answer.citation_check["invalid"] == ["[42]"]
    assert not answer.citation_check["grounded"]
    assert [c["n"] for c in answer.citations] == [1]
    assert all(len(c["snippet"]) <= 300 for c in answer.citations)
    assert answer.prompt_version.startswith("answer_v2@")
    user_msg = fake.calls[0][1]["content"]
    assert "[1] " in user_msg
    assert "https://example.org/" in user_msg
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute(
            "SELECT purpose, provider, status FROM core.llm_calls WHERE run_id = 'test-run' ORDER BY purpose"
        ).fetchall()
    assert rows == [("answer", "fake", "ok"), ("embed", test_settings.embed_provider, "ok")]


def test_ask_without_llm_is_extractive(clean_db: str, test_settings: Settings) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    answer = ask("Kubernetes PyTorch models", settings=test_settings, embedder=emb,
                 database_url=clean_db)  # fmt: skip
    assert answer.provider == "extractive"
    assert answer.citation_check["grounded"]
    assert answer.citations


@pytest.mark.parametrize(
    ("model_says", "replaced"),
    [
        ("Python (64%) is the most requested skill [S1].", True),
        ("Not enough data in the indexed vacancies.", True),
        ("Python (80%) is the most requested skill [S1].", False),
    ],
)
def test_misquoted_statistics_are_replaced_by_the_template(
    clean_db: str,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    model_says: str,
    replaced: bool,
) -> None:
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    stats = Stats(
        label="S1", tables="t", window_start=date(2026, 11, 26), window_end=date(2026, 12, 23),
        region="UA", seniority=None, n_vacancies=80, top_skills=[SkillCount("Python", 64, 0.8)],
    )  # fmt: skip
    monkeypatch.setattr("jobpulse.retrieval.rag.build_stats", lambda *_: stats)
    answer = ask("Most requested skills in Ukraine?", settings=test_settings, embedder=emb,
                 provider=FakeProvider([model_says]), database_url=clean_db)  # fmt: skip
    assert (answer.provider == "extractive") is replaced
    assert bool(answer.citation_check["fallback"]) is replaced
    assert "80%" in answer.answer
    assert "64%" not in answer.answer


def test_statistics_block_from_marts(test_database_url: str) -> None:
    """[S1] numbers come straight from the marts (present once the dbt test has built them)."""
    from jobpulse.retrieval.rag import build_stats

    with psycopg.connect(test_database_url) as conn:
        built = conn.execute("SELECT to_regclass('analytics.fct_vacancy') IS NOT NULL").fetchone()
        if not built or not built[0]:
            pytest.skip("marts not built in the test database (run tests/integration/test_dbt.py)")
        stats = build_stats(conn, None, None)
        assert stats is not None
        expected = conn.execute(
            "SELECT count(*) FROM analytics.fct_vacancy WHERE published_at >= %s AND published_at < %s::date + 1",
            (stats.window_start, stats.window_end),
        ).fetchone()
        assert expected is not None
        assert stats.n_vacancies == expected[0]
        assert (stats.window_end - stats.window_start).days == 27
        assert all(0 < s.share <= 1 for s in stats.top_skills)
        assert [s.n for s in stats.top_skills] == sorted(
            (s.n for s in stats.top_skills), reverse=True
        )
        junior = build_stats(conn, "EU_REMOTE", "junior")
        assert junior is not None
        assert junior.n_vacancies <= stats.n_vacancies
        assert junior.seniority == "junior-friendly"
        assert "[S1]" in junior.render()
