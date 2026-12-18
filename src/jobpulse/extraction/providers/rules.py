"""Deterministic keyword baseline — "provider" that needs no LLM.

Why it exists: (1) the pipeline and marts run end to end on a machine without Ollama, and
(2) it is the baseline every LLM must beat on the hand-labelled set. Its rows are stored with
model_id `rules-baseline` and prompt_version `rules_v1`, so they are never confused with LLM
output and can be switched off in dbt by the `current_model_id` var.

It reads the vacancy text from the rendered prompt (after "Text:") and applies regexes:
taxonomy aliases for skills, title keywords for seniority, CEFR / level words for English,
salary patterns, remote/hybrid/office words, domain keywords, "N+ years".
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from pydantic import ValidationError

from jobpulse.extraction.providers.base import LLMResult, Message
from jobpulse.extraction.schema import VacancyExtractionV1
from jobpulse.extraction.taxonomy import Taxonomy

RULES_VERSION = "rules_v1"

_SENIORITY = [
    ("intern", r"\b(intern|internship|trainee|стажер|стажист)\b"),
    ("lead", r"\b(lead|head of|principal|staff|architect|тімлід|тимлид)\b"),
    ("senior", r"\b(senior|sr\.?)\b"),
    ("middle", r"\b(middle|mid-level|mid)\b"),
    ("junior", r"\b(junior|jr\.?|entry[- ]level)\b"),
]
_ENGLISH = [
    ("fluent", r"\b(c2|native|fluent|вільн\w*|свободн\w*)\b"),
    ("advanced", r"\b(c1|advanced)\b"),
    ("upper_intermediate", r"\b(b2|upper[- ]intermediate|upper)\b"),
    ("intermediate", r"\b(b1|intermediate|pre[- ]intermediate)\b"),
    ("basic", r"\b(a1|a2|basic|elementary)\b"),
]
_ENGLISH_CONTEXT = re.compile(r"(english|англ)", re.IGNORECASE)
_REMOTE = re.compile(
    r"\b(remote|віддален\w*|удаленн\w*|remotely|work from home|fully distributed)\b", re.I
)
_HYBRID = re.compile(r"\b(hybrid|гібрид\w*|гибрид\w*)\b", re.I)
_ONSITE = re.compile(r"\b(on[- ]?site|in[- ]office|в офіс\w*|в офис\w*|office-based)\b", re.I)
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs|рок(?:и|ів)?|года|лет)", re.IGNORECASE)
_SALARY = re.compile(
    r"(?P<cur>\$|€|£|usd|eur|uah|грн|pln|gbp)\s?(?P<min>\d[\d\s,.]{2,})(?:\s*[–—-]\s*(?:\$|€|£)?\s?(?P<max>\d[\d\s,.]{2,}))?",
    re.IGNORECASE,
)
_CURRENCIES = {
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "uah": "UAH",
    "грн": "UAH",
    "pln": "PLN",
}
_DOMAINS: dict[str, str] = {
    "fintech": r"fintech|banking|\bbank\b|payments?|lending|insurance|банк|фінтех|страхов",
    "ecommerce": r"e-?commerce|marketplace|retail|online store|інтернет-магазин",
    "gamedev": r"gamedev|game studio|gaming|\bgames?\b|igaming",
    "healthcare": r"health|medical|clinical|pharma|hospital|медичн|медицин",
    "adtech": r"adtech|advertising|\brtb\b|programmatic|ad network",
    "edtech": r"edtech|education|learning platform|освіт",
    "telecom": r"telecom|mobile operator|телеком|оператор зв",
    "logistics": r"logistics|delivery|supply chain|shipping|логіст",
    "cybersecurity": r"cyber ?security|threat|siem|кібербезпек",
    "outsourcing": r"outsourc|outstaff|our client|for our client|нашого клієнта|аутсорс",
}


def _first(patterns: list[tuple[str, str]], text: str) -> tuple[str, str] | None:
    for value, pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return value, m.group(0)
    return None


# Aliases that are ordinary words in job texts ("the rest of", "go to", "agents of change").
# The rules baseline ignores them; their longer forms ("AWS Glue", "Golang") still match.
AMBIGUOUS_ALIASES = frozenset(
    [
        "go",
        "r",
        "rest",
        "apis",
        "agents",
        "delta",
        "glue",
        "lambda",
        "fabric",
        "beam",
        "arrow",
        "elastic",
        "shell",
        "composer",
        "foundry",
        "evals",
        "prompting",
        "cdc",
        "vertex",
        "ml",
        "ts",
        "js",
        "py",
        "pg",
        "containers",
        "kube",
        "unix",
        "agile",
        "scrum",
        "kanban",
        "excel",
        "cursor",
        "claude",
        "gemini",
        "mistral",
        "llama",
        "transformers",
        "cloud",
        "storage",
        "graph",
        "database",
    ]
)


def _num(s: str) -> int:
    """'4 000' / '90,000' / '5200.' → int (thousand separators and decimals dropped)."""
    return int(re.sub(r"[^\d]", "", s.split(".")[0] if re.search(r"\.\d{1,2}$", s) else s))


class RulesExtractor:
    def __init__(self, taxonomy: Taxonomy) -> None:
        self.taxonomy = taxonomy
        # One regex per alias; longest first so "spark sql" wins over "sql".
        keys = sorted(taxonomy.aliases, key=len, reverse=True)
        self._alias_res = [
            (
                k,
                re.compile(
                    rf"(?<![\w+#]){re.escape(k).replace(r'\ ', r'[\s_-]+')}(?![\w+#])", re.I
                ),
            )
            for k in keys
            if k not in AMBIGUOUS_ALIASES and len(k) >= 2
        ]

    def extract(self, title: str, text: str) -> dict[str, Any]:
        full = f"{title}\n{text}"
        evidence: dict[str, str] = {}

        skills: list[str] = []
        seen: set[str] = set()
        for key, rx in self._alias_res:
            m = rx.search(full)
            if m:
                sid = self.taxonomy.aliases[key]
                if sid not in seen:
                    seen.add(sid)
                    skills.append(self.taxonomy.skills[sid].canonical_name)

        sen = _first(_SENIORITY, title) or _first(_SENIORITY, text[:400])
        seniority = sen[0] if sen else "unknown"
        if sen:
            evidence["seniority"] = sen[1]

        english = "unknown"
        for line in full.splitlines():
            if _ENGLISH_CONTEXT.search(line):
                hit = _first(_ENGLISH, line)
                if hit:
                    english = hit[0]
                    evidence["english_level"] = line.strip()[:120]
                    break

        salary: dict[str, Any] = {
            "salary_min": None,
            "salary_max": None,
            "salary_currency": None,
            "salary_period": None,
        }
        sm = _SALARY.search(full)
        if sm:
            lo = _num(sm.group("min"))
            hi = _num(sm.group("max")) if sm.group("max") else lo
            period = (
                "year"
                if (lo >= 20000 and _CURRENCIES[sm.group("cur").lower()] != "UAH")
                else "month"
            )
            salary = {
                "salary_min": min(lo, hi),
                "salary_max": max(lo, hi),
                "salary_currency": _CURRENCIES[sm.group("cur").lower()],
                "salary_period": period,
            }
            evidence["salary"] = sm.group(0).strip()

        remote_policy = "unknown"
        for policy, rx in (("hybrid", _HYBRID), ("remote", _REMOTE), ("onsite", _ONSITE)):
            m = rx.search(full)
            if m:
                remote_policy = policy
                evidence["remote_policy"] = m.group(0)
                break

        counts = Counter({d: len(re.findall(p, full, re.IGNORECASE)) for d, p in _DOMAINS.items()})
        domain, n = counts.most_common(1)[0]
        domain = domain if n else "unknown"

        years = [int(y) for y in _YEARS.findall(full) if 0 < int(y) <= 15]
        result = {
            "skills": skills[:60],
            "seniority": seniority,
            "english_level": english,
            **salary,
            "remote_policy": remote_policy,
            "remote_regions": [],
            "domain": domain,
            "years_experience_min": min(years) if years else None,
            "evidence": evidence,
        }
        # Rules cannot be "repaired": if the salary guess is implausible, drop it.
        try:
            VacancyExtractionV1.model_validate(result)
        except ValidationError:
            result.update(
                salary_min=None, salary_max=None, salary_currency=None, salary_period=None
            )
            evidence.pop("salary", None)
        return result


class RulesProvider:
    """Adapter so the rules baseline goes through the same extractor code path as LLMs."""

    name = "rules"
    model_id = "rules-baseline"
    prompt_version_override = RULES_VERSION

    def __init__(self, taxonomy: Taxonomy) -> None:
        self._rules = RulesExtractor(taxonomy)

    async def aclose(self) -> None:
        return None

    async def generate_structured(
        self,
        messages: list[Message],
        json_schema: dict[str, Any] | None,
        *,
        temperature: float = 0.0,
        seed: int = 42,
    ) -> LLMResult:
        # The first user message is the vacancy; later ones would be repair turns.
        user = next(m["content"] for m in messages if m["role"] == "user")
        body = user.split("Text:", 1)[-1].rsplit("Answer:", 1)[0].strip()
        title, _, text = body.partition("\n")
        payload = self._rules.extract(title, text)
        return LLMResult(json.dumps(payload, ensure_ascii=False), 0, 0, 0, self.model_id)
