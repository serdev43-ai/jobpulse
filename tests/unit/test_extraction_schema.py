import json

import pytest
from pydantic import ValidationError

from jobpulse.extraction.prompts import load_prompt
from jobpulse.extraction.schema import VacancyExtractionV1, json_schema

pytestmark = pytest.mark.unit

BASE = {"skills": ["Python", " python ", "dbt"], "seniority": "middle"}


def test_defaults_and_dedup() -> None:
    m = VacancyExtractionV1.model_validate(BASE)
    assert m.skills == ["Python", "dbt"]
    assert m.english_level.value == "unknown"
    assert m.salary_min is None


@pytest.mark.parametrize(
    ("salary", "error"),
    [
        (
            {
                "salary_min": 5000,
                "salary_max": 3000,
                "salary_currency": "USD",
                "salary_period": "month",
            },
            "salary_min",
        ),
        ({"salary_min": 3000, "salary_period": "month"}, "currency"),
        ({"salary_min": 3000, "salary_currency": "USD"}, "period"),
        ({"salary_min": 500, "salary_currency": "USD", "salary_period": "year"}, "implausible"),
        (
            {"salary_max": 900_000, "salary_currency": "USD", "salary_period": "month"},
            "implausible",
        ),
    ],
)
def test_salary_validators(salary: dict[str, object], error: str) -> None:
    with pytest.raises(ValidationError, match=error):
        VacancyExtractionV1.model_validate({**BASE, **salary})


def test_plausible_uah_and_year_salaries() -> None:
    VacancyExtractionV1.model_validate(
        {
            **BASE,
            "salary_min": 60000,
            "salary_max": 90000,
            "salary_currency": "UAH",
            "salary_period": "month",
        }
    )
    VacancyExtractionV1.model_validate(
        {**BASE, "salary_max": 90000, "salary_currency": "EUR", "salary_period": "year"}
    )


def test_currency_without_amount_is_dropped() -> None:
    m = VacancyExtractionV1.model_validate({**BASE, "salary_currency": "USD"})
    assert m.salary_currency is None


def test_unknown_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        VacancyExtractionV1.model_validate({**BASE, "company_size": 50})


def test_json_schema_is_serialisable() -> None:
    schema = json_schema()
    assert schema["type"] == "object"
    json.dumps(schema)


def test_prompt_version_is_content_hash() -> None:
    p = load_prompt("extract_v1")
    assert p.version.startswith("extract_v1@")
    assert len(p.version.split("@")[1]) == 10
    msgs = p.render(title="Data Engineer {x}", company="Acme", text="Use {title} and dbt")
    assert msgs[0]["role"] == "system"
    assert "Data Engineer {x} — Acme" in msgs[1]["content"]
    assert "Use {title} and dbt" in msgs[1]["content"]
