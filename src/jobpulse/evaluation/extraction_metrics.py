"""Pure metric functions for extraction accuracy (unit-tested, no IO)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

CATEGORICAL_FIELDS = ("seniority", "english_level", "remote_policy", "domain", "salary_currency")


@dataclass
class PRF:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or p + r == 0:
            return None
        return 2 * p * r / (p + r)


def _within(a: float | None, b: float | None, tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= tol * max(abs(b), 1)


RAW_PREFIX = "raw:"  # skills the taxonomy does not know, compared as normalised text


def _count(prf: PRF, pred: set[str], gold: set[str]) -> None:
    prf.tp += len(pred & gold)
    prf.fp += len(pred - gold)
    prf.fn += len(gold - pred)


def _prf(prf: PRF) -> dict[str, float | None]:
    return {"precision": prf.precision, "recall": prf.recall, "f1": prf.f1,
            "tp": prf.tp, "fp": prf.fp, "fn": prf.fn}  # fmt: skip


def score_pairs(
    pairs: Iterable[tuple[Mapping[str, Any], Mapping[str, Any], set[str], set[str]]],
) -> dict[str, Any]:
    """pairs: (predicted payload, gold label, predicted skill_ids, gold skill_ids).

    Skills are scored twice: `skills` counts every phrase, `skills_taxonomy` only the ones the
    taxonomy maps. The marts are built from mapped skills only, so a free-text phrase such as
    "CI/CD pipelines" costs precision in the first number but never reaches a chart.
    """
    n = 0
    correct = dict.fromkeys(CATEGORICAL_FIELDS, 0)
    salary_exact = salary_10 = 0
    skills, mapped = PRF(), PRF()
    for pred, gold, pred_skills, gold_skills in pairs:
        n += 1
        for f in CATEGORICAL_FIELDS:
            correct[f] += int((pred.get(f) or None) == (gold.get(f) or None))
        lo_p, hi_p = pred.get("salary_min"), pred.get("salary_max")
        lo_g, hi_g = gold.get("salary_min"), gold.get("salary_max")
        salary_exact += int(lo_p == lo_g and hi_p == hi_g)
        salary_10 += int(_within(lo_p, lo_g, 0.10) and _within(hi_p, hi_g, 0.10))
        _count(skills, pred_skills, gold_skills)
        _count(
            mapped,
            {s for s in pred_skills if not s.startswith(RAW_PREFIX)},
            {s for s in gold_skills if not s.startswith(RAW_PREFIX)},
        )
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "accuracy": {f: correct[f] / n for f in CATEGORICAL_FIELDS},
        "salary_exact": salary_exact / n,
        "salary_within_10pct": salary_10 / n,
        "skills": _prf(skills),
        "skills_taxonomy": _prf(mapped),
    }


_NO_QUOTE = {"", "unknown", "none", "null", "n a", "not specified", "not stated", "not mentioned"}


def _words(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def quote_check(evidence: Mapping[str, str], text: str) -> tuple[int, int]:
    """(quotes found word for word in the text, quotes given). Catches evidence the model made up,
    stitched from several places or copied from the prompt's own examples. Quotes are stored cut
    at 200 characters, so only their first 180 are compared."""
    source = _words(text)
    quotes = [q for q in map(_words, evidence.values()) if q not in _NO_QUOTE]
    return sum(q[:180] in source for q in quotes), len(quotes)
