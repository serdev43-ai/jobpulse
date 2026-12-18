"""Pure metric functions for extraction accuracy (unit-tested, no IO)."""

from __future__ import annotations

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


def score_pairs(
    pairs: Iterable[tuple[Mapping[str, Any], Mapping[str, Any], set[str], set[str]]],
) -> dict[str, Any]:
    """pairs: (predicted payload, gold label, predicted skill_ids, gold skill_ids)."""
    n = 0
    correct = dict.fromkeys(CATEGORICAL_FIELDS, 0)
    salary_exact = salary_10 = 0
    skills = PRF()
    for pred, gold, pred_skills, gold_skills in pairs:
        n += 1
        for f in CATEGORICAL_FIELDS:
            correct[f] += int((pred.get(f) or None) == (gold.get(f) or None))
        lo_p, hi_p = pred.get("salary_min"), pred.get("salary_max")
        lo_g, hi_g = gold.get("salary_min"), gold.get("salary_max")
        salary_exact += int(lo_p == lo_g and hi_p == hi_g)
        salary_10 += int(_within(lo_p, lo_g, 0.10) and _within(hi_p, hi_g, 0.10))
        skills.tp += len(pred_skills & gold_skills)
        skills.fp += len(pred_skills - gold_skills)
        skills.fn += len(gold_skills - pred_skills)
    if n == 0:
        return {"n": 0}
    return {
        "n": n,
        "accuracy": {f: correct[f] / n for f in CATEGORICAL_FIELDS},
        "salary_exact": salary_exact / n,
        "salary_within_10pct": salary_10 / n,
        "skills": {"precision": skills.precision, "recall": skills.recall, "f1": skills.f1,
                   "tp": skills.tp, "fp": skills.fp, "fn": skills.fn},
    }  # fmt: skip
