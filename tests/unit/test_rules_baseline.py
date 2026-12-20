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


@pytest.fixture(scope="module")
def rules_v2() -> RulesExtractor:
    return RulesExtractor(Taxonomy.from_csv(CSV), "rules_v2")


def test_v2_ignores_money_that_is_not_pay(rules: RulesExtractor, rules_v2: RulesExtractor) -> None:
    text = "WinWin raised at a $880 млн valuation. Salary $4000 – 5000 per month."
    assert rules.extract("Data Engineer", text)["salary_min"] == 880  # the v1 mistake
    v2 = rules_v2.extract("Data Engineer", text)
    assert (v2["salary_min"], v2["salary_max"], v2["salary_currency"]) == (4000, 5000, "USD")


def test_v2_prefers_the_listed_salary_and_reads_suffix_currencies(
    rules_v2: RulesExtractor,
) -> None:
    listed = rules_v2.extract(
        "Data Engineer", "Listed salary: 3000–4500 USD per month\n\nWe pay up to $9000 bonus."
    )
    assert (listed["salary_min"], listed["salary_max"], listed["salary_period"]) == (
        3000,
        4500,
        "month",
    )
    pln = rules_v2.extract("Data Engineer", "Wynagrodzenie: 15 000 - 20 000 PLN netto")
    assert (pln["salary_min"], pln["salary_max"], pln["salary_currency"]) == (15000, 20000, "PLN")


def test_v2_english_words_and_domain_conventions(rules_v2: RulesExtractor) -> None:
    out = rules_v2.extract(
        "Data Engineer",
        "Good English is required.\nBenefits: health insurance, delivered lunches.\n"
        "We build a sportsbook and casino platform (iGaming).",
    )
    assert out["english_level"] == "upper_intermediate"
    assert out["domain"] == "other"


def test_provider_follows_the_prompt_version() -> None:
    provider = RulesProvider(Taxonomy.from_csv(CSV))
    assert provider.prompt_version_override == "rules_v1"
    provider.bind_prompt("extract_v2")
    assert provider.prompt_version_override == "rules_v2"
    provider.bind_prompt("extract_v9")  # unknown prompt → the v1 rules
    assert provider.prompt_version_override == "rules_v1"
    with pytest.raises(ValueError, match="unknown rules version"):
        RulesExtractor(Taxonomy.from_csv(CSV), "rules_v9")
