from pathlib import Path

import pytest

from jobpulse.extraction.taxonomy import Taxonomy, normalize_key

pytestmark = pytest.mark.unit

CSV = Path(__file__).resolve().parents[2] / "dbt/jobpulse/seeds/skill_taxonomy.csv"


@pytest.fixture(scope="module")
def tax() -> Taxonomy:
    return Taxonomy.from_csv(CSV)


@pytest.mark.parametrize(
    ("raw", "skill_id"),
    [
        ("Postgres", "postgres"),
        ("PostgreSQL", "postgres"),
        ("psql", "postgres"),
        ("GCP", "gcp"),
        ("Google Cloud", "gcp"),
        ("k8s", "kubernetes"),
        ("EKS", "kubernetes"),
        ("Apache Spark", "spark"),
        ("PySpark", "spark"),
        ("Spark SQL", "spark"),
        ("MS SQL", "sql_server"),
        ("SQL Server", "sql_server"),
        ("Azure Data Factory", "adf"),
        ("ADF", "adf"),
        ("Airflow 2.x", "airflow"),
        ("apache-airflow", "airflow"),
        ("dbt Core", "dbt"),
        ("Power BI", "power_bi"),
        ("PowerBI", "power_bi"),
        ("AWS Glue", "aws_glue"),
        ("pgvector", "vector_db"),
        ("Retrieval-Augmented Generation", "rag"),
        ("LangGraph", "langchain"),
        ("Model Context Protocol", "mcp"),
    ],
)
def test_aliases(tax: Taxonomy, raw: str, skill_id: str) -> None:
    assert tax.match(raw).skill_id == skill_id


def test_fuzzy_catches_typos_but_not_short_keys(tax: Taxonomy) -> None:
    m = tax.match("Databrick")
    assert m.skill_id == "databricks"
    assert m.method == "fuzzy"
    assert tax.match("Rx").skill_id is None  # short keys never fuzzy-match


def test_unmapped(tax: Taxonomy) -> None:
    m = tax.match("Communication skills")
    assert m.skill_id is None
    assert m.method == "unmapped"


def test_normalize_key() -> None:
    assert normalize_key("  Apache_Airflow v2.7 ") == "apache airflow"
    assert normalize_key("Kafka (Confluent)") == "kafka"


def test_taxonomy_has_no_conflicting_aliases_and_ai_flags(tax: Taxonomy) -> None:
    assert len(tax.skills) >= 140
    ai = {s.skill_id for s in tax.skills.values() if s.is_ai_skill}
    assert {"llm", "rag", "vector_db", "mcp", "langchain"} <= ai
    assert "spark" not in ai
