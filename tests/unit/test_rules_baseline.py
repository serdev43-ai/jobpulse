import asyncio
import json
from pathlib import Path

import pytest

from jobpulse.extraction.prompts import load_prompt
from jobpulse.extraction.providers.rules import RulesExtractor, RulesProvider
from jobpulse.extraction.schema import VacancyExtractionV1
from jobpulse.extraction.taxonomy import Taxonomy

pytestmark = pytest.mark.unit
CSV = Path(__file__).resolve().parents[2] / "dbt/jobpulse/seeds/skill_taxonomy.csv"


@pytest.fixture(scope="module")
def rules() -> RulesExtractor:
    return RulesExtractor(Taxonomy.from_csv(CSV))


def test_extracts_stated_facts(rules: RulesExtractor) -> None:
    text = (
        "Location: Київ, віддалено\nListed salary: 2500–3500 USD per month\n\n"
        "Requirements:\n- 3+ years with Python, PySpark and Airflow\n- dbt, Snowflake\n"
        "- English: Upper-Intermediate (B2)\nWe are a fintech product; fully remote."
    )
    out = rules.extract("Middle Data Engineer", text)
    VacancyExtractionV1.model_validate(out)
    assert {"Python", "Apache Spark", "Apache Airflow", "dbt", "Snowflake"} <= set(out["skills"])
    assert out["seniority"] == "middle"
    assert out["english_level"] == "upper_intermediate"
    assert out["remote_policy"] == "remote"
    assert out["domain"] == "fintech"
    assert out["years_experience_min"] == 3


def test_ambiguous_words_are_not_skills(rules: RulesExtractor) -> None:
    out = rules.extract("Data Engineer", "Go to the rest of the team; agents of change. Delta.")
    assert out["skills"] == []
    assert out["seniority"] == "unknown"


def test_implausible_salary_dropped(rules: RulesExtractor) -> None:
    out = rules.extract("Data Engineer", "Budget $5 000 000 for the project")
    assert out["salary_min"] is None
    VacancyExtractionV1.model_validate(out)


def test_provider_ignores_repair_turns(rules: RulesExtractor) -> None:
    provider = RulesProvider(rules.taxonomy)
    msgs = load_prompt("extract_v1").render(
        title="Senior Data Engineer", company=None, text="Python"
    )
    msgs = [
        *msgs,
        {"role": "assistant", "content": "{}"},
        {"role": "user", "content": "Fix: Kafka"},
    ]
    res = asyncio.run(provider.generate_structured(msgs, None))
    payload = json.loads(res.text)
    assert payload["skills"] == ["Python"]
    assert payload["seniority"] == "senior"
