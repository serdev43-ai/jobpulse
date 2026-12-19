"""Five small multilingual vacancies shared by the index / retrieval / RAG tests."""

from datetime import UTC, datetime, timedelta

import psycopg

from jobpulse.clean.dedup import dedup_key
from jobpulse.clean.hashing import sha256_hex

NOW = datetime(2026, 12, 17, tzinfo=UTC)

VACANCIES = [
    ("v1", "dou", "UA", "Middle Data Engineer", "Acme",
     "Вимоги:\n- Python, SQL, Apache Airflow\n- досвід з dbt\nМи пропонуємо:\n- віддалена робота"),
    ("v2", "djinni", "UA", "Senior Data Engineer", "Beta",
     "Requirements:\n- Spark and Kafka streaming\n- AWS Glue\nWe offer:\n- remote"),
    ("v3", "himalayas", "EU_REMOTE", "ML Engineer", "Gamma",
     "About the role\nYou will train models with PyTorch and deploy them on Kubernetes.\n"
     "Nice to have:\n- MLOps, Kubeflow"),
    ("v4", "arbeitnow", "EU_REMOTE", "Analytics Engineer", "Delta",
     "Deine Aufgaben\n- dbt Modelle auf Snowflake\n- Looker Dashboards\nWir bieten\n- remote in EU"),
    ("v5", "himalayas", "EU_REMOTE", "Data Analyst", "Epsilon",
     "Requirements: SQL, Power BI and Excel. " + "We analyse marketing data every day. " * 60),
]  # fmt: skip


def seed_vacancies(url: str) -> None:
    with psycopg.connect(url) as conn:
        for i, (vid, source, region, title, company, text) in enumerate(VACANCIES):
            conn.execute(
                """INSERT INTO core.vacancies (vacancy_id, source, source_item_id, source_url, title,
                       company, region, published_at, first_seen_at, last_seen_at,
                       description_clean, text_completeness, lang, content_hash, dedup_key)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'full', 'en', %s, %s)""",
                (vid, source, vid, f"https://example.org/{vid}", title, company, region,
                 NOW - timedelta(days=i), NOW, NOW, text, sha256_hex(text), dedup_key(company, title)),
            )  # fmt: skip
