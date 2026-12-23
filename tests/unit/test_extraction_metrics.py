import pytest

from jobpulse.evaluation.extraction_metrics import quote_check, score_pairs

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


def test_phrases_outside_the_taxonomy_only_affect_the_strict_skills_score() -> None:
    gold = {"salary_min": None, "salary_max": None}
    r = score_pairs([(dict(gold), gold, {"python", "raw:ci/cd pipelines"}, {"python"})])
    assert r["skills"]["precision"] == 0.5
    assert r["skills_taxonomy"]["precision"] == 1.0


def test_quote_check_ignores_placeholders_and_catches_invented_quotes() -> None:
    text = "Senior Data Engineer. English: B2 or higher; remote."
    evidence = {
        "seniority": "senior data engineer",
        "english_level": "Fluent English",
        "salary": "not specified",
    }
    assert quote_check(evidence, text) == (1, 2)
