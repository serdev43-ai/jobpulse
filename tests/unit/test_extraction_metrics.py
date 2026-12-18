import pytest

from jobpulse.evaluation.extraction_metrics import score_pairs

pytestmark = pytest.mark.unit


def test_score_pairs() -> None:
    gold = {"seniority": "senior", "english_level": "unknown", "remote_policy": "remote",
            "domain": "fintech", "salary_currency": "USD", "salary_min": 4000, "salary_max": 5000}  # fmt: skip
    pred_ok = dict(gold)
    pred_bad = {**gold, "seniority": "middle", "salary_min": 4300, "salary_max": 5000}
    r = score_pairs(
        [
            (pred_ok, gold, {"python", "sql"}, {"python", "sql", "dbt"}),
            (pred_bad, gold, {"python", "kafka"}, {"python"}),
        ]
    )
    assert r["n"] == 2
    assert r["accuracy"]["seniority"] == 0.5
    assert r["accuracy"]["domain"] == 1.0
    assert r["salary_exact"] == 0.5
    assert r["salary_within_10pct"] == 1.0
    assert r["skills"]["tp"] == 3
    assert r["skills"]["fp"] == 1
    assert r["skills"]["fn"] == 1
    assert r["skills"]["f1"] == pytest.approx(0.75)


def test_empty() -> None:
    assert score_pairs([]) == {"n": 0}


def test_null_salaries_match() -> None:
    gold = {"salary_min": None, "salary_max": None}
    r = score_pairs([(dict(gold), gold, set(), set())])
    assert r["salary_exact"] == 1.0
    assert r["salary_within_10pct"] == 1.0
    assert r["skills"]["f1"] is None
