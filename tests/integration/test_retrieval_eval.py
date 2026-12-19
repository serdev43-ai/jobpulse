"""The CI retrieval gate, run locally: fixture + precomputed bge-m3 vectors → metrics ≥ thresholds."""

import pytest

from jobpulse.evaluation.retrieval_eval import check, run_fixture

pytestmark = pytest.mark.integration


def test_fixture_eval_meets_thresholds(test_database_url: str) -> None:
    result, model_id = run_fixture(test_database_url)
    assert model_id.startswith("BAAI/bge-m3@")
    assert result["n_questions"] == 10
    report = {"dataset": "fixture", "result": result}
    assert check(report) == []
    again, _ = run_fixture(test_database_url)
    assert again["metrics"] == result["metrics"]  # deterministic
