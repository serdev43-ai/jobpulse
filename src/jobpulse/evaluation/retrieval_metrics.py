"""Ranking metrics over vacancy ids (pure functions, unit-tested).

A ranking is the list of distinct vacancy ids a retriever returned, best first. Chunks are
collapsed to their vacancy before scoring: the user is looking for vacancies, not chunks.
"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import mean


def hit_at_k(ranking: Sequence[str], relevant: set[str], k: int) -> float:
    """1 if any relevant vacancy is in the top k."""
    return 1.0 if any(v in relevant for v in ranking[:k]) else 0.0


def recall_at_k(ranking: Sequence[str], relevant: set[str], k: int) -> float:
    """Share of relevant vacancies found in the top k (plain recall: with more than k relevant
    vacancies the maximum is k / |relevant|)."""
    if not relevant:
        return 0.0
    return len(set(ranking[:k]) & relevant) / len(relevant)


def reciprocal_rank(ranking: Sequence[str], relevant: set[str], k: int = 10) -> float:
    """1 / position of the first relevant vacancy within the top k, else 0 (MRR@k per query)."""
    for i, v in enumerate(ranking[:k], start=1):
        if v in relevant:
            return 1.0 / i
    return 0.0


def dedupe(ids: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(ids))


def summarize(per_query: Sequence[dict[str, float]]) -> dict[str, float]:
    if not per_query:
        return {}
    keys = per_query[0].keys()
    return {k: round(mean(q[k] for q in per_query), 4) for k in keys}
