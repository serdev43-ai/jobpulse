"""Draft the RAG golden set from transparent relevance rules over the local data.

    uv run python scripts/draft_rag_golden.py            # writes evaluation/golden/rag_golden.jsonl

Each question has a rule (regex over title or title+description, optional region). The
relevant vacancy ids are whatever the rule matches *now* in core.vacancies — nothing is invented.
Every entry is marked `verified_by_owner: false` until the owner reviews it
(`relevant_vacancy_ids` may then be edited by hand; re-running this script would overwrite them,
so it refuses to touch entries already verified by the owner or reviewed by the assistant).

Known bias, stated in docs/evaluation.md: keyword rules favour exact-term matching, so these
labels flatter full-text search; questions are paraphrased and multilingual to soften that.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from jobpulse.config import get_settings

OUT = Path("evaluation/golden/rag_golden.jsonl")

# id, lang, question, scope ("title" | "text"), regex, region filter, outline
QUESTIONS: list[tuple[str, str, str, str, str, str | None, str]] = [
    ("q01", "en", "Which roles involve MLOps tooling such as MLflow or Kubeflow?", "text", r"mlops|kubeflow|mlflow", None, "Lists vacancies that mention MLOps / MLflow / Kubeflow, with links."),
    ("q02", "uk", "Де шукають фахівців з комп'ютерного зору?", "text", r"computer vision|opencv|комп.ютерн\w* зор", None, "Vacancies that ask for computer vision experience."),
    ("q03", "ru", "Где в требованиях есть ClickHouse?", "text", r"clickhouse", None, "Vacancies that use ClickHouse."),
    ("q04", "en", "Jobs building dashboards in Tableau", "text", r"tableau", None, "Vacancies that mention Tableau."),
    ("q05", "en", "Data jobs where German language skills are needed", "text", r"deutsch|german", None, "Vacancies that require or prefer German."),
    ("q06", "uk", "Вакансії з даних у фінтеху, банкінгу чи платежах", "text", r"fintech|banking|payments|фінтех|банк", None, "Fintech / banking / payments data vacancies."),
    ("q07", "ru", "Вакансии, где нужен AWS Glue", "text", r"aws glue|\mglue\M", None, "Vacancies with AWS Glue."),
    ("q08", "en", "Stream processing roles with Apache Flink", "text", r"flink", None, "Vacancies mentioning Flink."),
    ("q09", "uk", "Інженер даних, який пише на Scala", "text", r"\mscala\M", None, "Vacancies that use Scala."),
    ("q10", "ru", "Кто использует Dagster для оркестрации?", "text", r"dagster", None, "Vacancies that use Dagster."),
    ("q11", "en", "Search engineering with Elasticsearch or OpenSearch", "text", r"elasticsearch|opensearch", None, "Vacancies with Elasticsearch / OpenSearch."),
    ("q12", "uk", "Робота з обробкою природної мови (NLP)", "text", r"\mnlp\M|natural language|обробк\w* природн", None, "NLP vacancies."),
    ("q13", "en", "Entry-level, junior or internship positions in data", "title", r"junior|intern|trainee", None, "Junior / intern / trainee vacancies."),
    ("q14", "ru", "Позиции тимлида, principal или head of data", "title", r"\mlead\M|head of|principal", None, "Lead / head / principal vacancies."),
    ("q15", "uk", "Вакансії analytics engineer", "title", r"analytics engineer", None, "Analytics engineer vacancies."),
    ("q16", "ru", "Где нужен Looker?", "text", r"looker", None, "Vacancies with Looker."),
    ("q17", "en", "Warehouse work on Amazon Redshift", "text", r"redshift", None, "Vacancies with Redshift."),
    ("q18", "en", "Remote EU roles that need Kubernetes", "text", r"kubernetes|\mk8s\M", "EU_REMOTE", "EU-remote vacancies with Kubernetes."),
    ("q19", "uk", "Віддалені вакансії в ЄС з Airflow", "text", r"airflow", "EU_REMOTE", "EU-remote vacancies with Airflow."),
    ("q20", "ru", "Удалённые вакансии в Европе с dbt", "text", r"\mdbt\M", "EU_REMOTE", "EU-remote vacancies with dbt."),
    ("q21", "en", "Deep learning with PyTorch, remote in Europe", "text", r"pytorch", "EU_REMOTE", "EU-remote vacancies with PyTorch."),
    ("q22", "uk", "Робота з LLM та RAG у Європі віддалено", "text", r"\mllms?\M|langchain|retrieval[- ]augmented|\mrag\M", "EU_REMOTE", "EU-remote LLM / RAG vacancies."),
    ("q23", "en", "Kafka streaming jobs open to remote EU candidates", "text", r"kafka", "EU_REMOTE", "EU-remote vacancies with Kafka."),
    ("q24", "ru", "Snowflake, удалённо из Европы", "text", r"snowflake", "EU_REMOTE", "EU-remote vacancies with Snowflake."),
    ("q25", "uk", "Databricks для віддаленої роботи в ЄС", "text", r"databricks", "EU_REMOTE", "EU-remote vacancies with Databricks."),
    ("q26", "en", "Infrastructure as code with Terraform for remote EU data roles", "text", r"terraform", "EU_REMOTE", "EU-remote vacancies with Terraform."),
    ("q27", "ru", "BigQuery и Google Cloud, удалённо в Европе", "text", r"bigquery", "EU_REMOTE", "EU-remote vacancies with BigQuery."),
    ("q28", "en", "Data architect positions", "title", r"architect", None, "Data architect vacancies."),
]  # fmt: skip

SQL = """
SELECT vacancy_id FROM core.vacancies
WHERE is_canonical AND archived_at IS NULL AND ({col}) ~* %s
  AND (%s::text IS NULL OR region = %s::text)
ORDER BY vacancy_id
"""


def main() -> None:
    existing: dict[str, dict[str, object]] = {}
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                existing[row["id"]] = row
    today = datetime.now(UTC).date().isoformat()
    rows: list[dict[str, object]] = []
    with psycopg.connect(get_settings().database_url) as conn:
        for qid, lang, question, scope, regex, region, outline in QUESTIONS:
            if existing.get(qid, {}).get("verified_by_owner") or existing.get(qid, {}).get(
                "reviewed_by"
            ):
                rows.append(existing[qid])
                continue
            col = "title" if scope == "title" else "title || ' ' || description_clean"
            ids = [
                r[0] for r in conn.execute(SQL.format(col=col).encode(), (regex, region, region))
            ]
            rows.append(
                {
                    "id": qid,
                    "lang": lang,
                    "question": question,
                    "filters": {"region": region} if region else {},
                    "relevance_rule": {"scope": scope, "regex": regex, "region": region},
                    "relevant_vacancy_ids": ids,
                    "reference_outline": outline,
                    "drafted_by": "assistant (rule-based draft)",
                    "drafted_at": today,
                    "verified_by_owner": False,
                }
            )
    OUT.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    sizes = [len(r["relevant_vacancy_ids"]) for r in rows]  # type: ignore[arg-type]
    print(f"wrote {OUT}: {len(rows)} questions, relevant per question {min(sizes)}..{max(sizes)}")


if __name__ == "__main__":
    main()
