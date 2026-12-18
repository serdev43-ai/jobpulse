"""Extraction schema v1: what we pull out of a vacancy text.

The same Pydantic model is (1) sent to the LLM as a JSON schema (Ollama structured outputs /
Gemini response schema), (2) used to validate the answer, and (3) exported to
docs/schemas/extraction_v1.json. Every enum has an explicit "unknown" so the model is never
forced to guess; validators reject internally inconsistent answers, which triggers a repair turn.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Seniority(StrEnum):
    intern = "intern"
    junior = "junior"
    middle = "middle"
    senior = "senior"
    lead = "lead"
    unknown = "unknown"


class EnglishLevel(StrEnum):
    none = "none"
    basic = "basic"
    intermediate = "intermediate"
    upper_intermediate = "upper_intermediate"
    advanced = "advanced"
    fluent = "fluent"
    unknown = "unknown"


class Currency(StrEnum):
    USD = "USD"
    EUR = "EUR"
    UAH = "UAH"
    GBP = "GBP"
    PLN = "PLN"


class SalaryPeriod(StrEnum):
    month = "month"
    year = "year"
    hour = "hour"


class RemotePolicy(StrEnum):
    remote = "remote"
    hybrid = "hybrid"
    onsite = "onsite"
    unknown = "unknown"


class Domain(StrEnum):
    fintech = "fintech"
    ecommerce = "ecommerce"
    gamedev = "gamedev"
    healthcare = "healthcare"
    adtech = "adtech"
    edtech = "edtech"
    telecom = "telecom"
    logistics = "logistics"
    cybersecurity = "cybersecurity"
    govtech = "govtech"
    outsourcing = "outsourcing"
    other = "other"
    unknown = "unknown"


# Rough plausibility bounds in USD-equivalent per period; UAH/PLN are scaled by these factors.
_TO_USD = {
    Currency.USD: 1.0,
    Currency.EUR: 1.1,
    Currency.GBP: 1.25,
    Currency.UAH: 1 / 42,
    Currency.PLN: 0.25,
}
_BOUNDS_USD = {
    SalaryPeriod.month: (100, 60_000),
    SalaryPeriod.year: (1_200, 1_000_000),
    SalaryPeriod.hour: (3, 500),
}

EXTRACTED_FIELDS = (
    "skills",
    "seniority",
    "english_level",
    "salary",
    "remote_policy",
    "remote_regions",
    "domain",
    "years_experience_min",
)


class VacancyExtractionV1(BaseModel):
    """Structured facts stated in one vacancy. Unknown → 'unknown' / null, never a guess."""

    model_config = ConfigDict(extra="forbid", use_enum_values=False)

    skills: list[str] = Field(
        default_factory=list,
        max_length=60,
        description="Technologies, tools and skills required or nice-to-have, short names "
        "(e.g. 'Python', 'Airflow', 'dbt', 'AWS Glue').",
    )
    seniority: Seniority = Seniority.unknown
    english_level: EnglishLevel = EnglishLevel.unknown
    salary_min: int | None = Field(default=None, ge=0)
    salary_max: int | None = Field(default=None, ge=0)
    salary_currency: Currency | None = None
    salary_period: SalaryPeriod | None = None
    remote_policy: RemotePolicy = RemotePolicy.unknown
    remote_regions: list[str] = Field(
        default_factory=list, max_length=20, description="Where remote candidates may live."
    )
    domain: Domain = Domain.unknown
    years_experience_min: int | None = Field(default=None, ge=0, le=30)
    evidence: dict[str, str] = Field(
        default_factory=dict,
        description="field name → short quote (≤ 15 words) from the text supporting it.",
    )

    @field_validator("skills", "remote_regions")
    @classmethod
    def _strip_dedupe(cls, values: list[str]) -> list[str]:
        seen: dict[str, str] = {}
        for v in values:
            v = v.strip()
            if v and v.lower() not in seen:
                seen[v.lower()] = v
        return list(seen.values())

    @field_validator("evidence")
    @classmethod
    def _short_quotes(cls, ev: dict[str, str]) -> dict[str, str]:
        return {k: v.strip()[:200] for k, v in ev.items() if v and v.strip()}

    @model_validator(mode="after")
    def _salary_consistent(self) -> Self:
        lo, hi = self.salary_min, self.salary_max
        if lo is None and hi is None:
            if self.salary_currency is not None or self.salary_period is not None:
                # Currency without an amount carries no information; drop it quietly.
                self.salary_currency = None
                self.salary_period = None
            return self
        if lo is not None and hi is not None and lo > hi:
            raise ValueError("salary_min must be <= salary_max")
        if self.salary_currency is None:
            raise ValueError("salary_currency is required when a salary amount is given")
        if self.salary_period is None:
            raise ValueError("salary_period is required when a salary amount is given")
        low_b, high_b = _BOUNDS_USD[self.salary_period]
        factor = _TO_USD[self.salary_currency]
        for amount in (lo, hi):
            if amount is not None and not (low_b <= amount * factor <= high_b):
                raise ValueError(
                    f"salary {amount} {self.salary_currency.value}/{self.salary_period.value} "
                    "is implausible; check the period and currency"
                )
        return self


def json_schema() -> dict[str, object]:
    return VacancyExtractionV1.model_json_schema()


def export_json_schema(path: Path = Path("docs/schemas/extraction_v1.json")) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    export_json_schema()
