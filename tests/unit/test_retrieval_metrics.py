import pytest

from jobpulse.evaluation.retrieval_metrics import (
    dedupe,
    hit_at_k,
    recall_at_k,
    reciprocal_rank,
    summarize,
)

pytestmark = pytest.mark.unit


def test_metrics_on_a_hand_computed_ranking() -> None:
    ranking = ["a", "b", "c", "d", "e", "f"]
    relevant = {"c", "f", "z"}
    assert hit_at_k(ranking, relevant, 2) == 0.0
    assert hit_at_k(ranking, relevant, 3) == 1.0
    assert recall_at_k(ranking, relevant, 5) == pytest.approx(1 / 3)
    assert recall_at_k(ranking, relevant, 10) == pytest.approx(2 / 3)
    assert reciprocal_rank(ranking, relevant) == pytest.approx(1 / 3)
    assert reciprocal_rank(ranking, relevant, k=2) == 0.0


def test_edge_cases() -> None:
    assert recall_at_k(["a"], set(), 10) == 0.0
    assert reciprocal_rank([], {"a"}) == 0.0
    assert dedupe(["a", "b", "a", "c", "b"]) == ["a", "b", "c"]
    assert summarize([]) == {}
    assert summarize([{"x": 1.0}, {"x": 0.0}]) == {"x": 0.5}
