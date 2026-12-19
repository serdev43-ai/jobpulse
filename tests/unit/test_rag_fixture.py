import json
from pathlib import Path

import pytest

from jobpulse.clean.pii import contains_pii
from jobpulse.evaluation.rag_fixture import FIXTURE_DIR, SNIPPET_CHARS, rule_matches, snippet_around

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def test_snippet_is_centred_on_the_match_and_capped() -> None:
    text = ("intro words " * 100) + "We orchestrate with Dagster daily. " + ("outro words " * 100)
    snip = snippet_around(text, r"dagster")
    assert len(snip) <= SNIPPET_CHARS
    assert "Dagster" in snip
    assert snippet_around("short text", r"nothing") == "short text"


def test_rules_use_postgres_word_boundaries() -> None:
    row = {"title": "Data Engineer", "snippet": "Scala and Spark", "region": "UA"}
    assert rule_matches({"scope": "text", "regex": r"\mscala\M", "region": None}, row)
    assert not rule_matches({"scope": "text", "regex": r"\mscal\M", "region": None}, row)
    assert not rule_matches({"scope": "title", "regex": r"scala", "region": None}, row)
    assert not rule_matches({"scope": "text", "regex": r"scala", "region": "EU_REMOTE"}, row)


def test_committed_fixture_is_public_safe() -> None:
    """Only snippets (≤ 300 chars), no PII, attribution kept: the fixture is public in git."""
    rows = [
        json.loads(line)
        for line in (ROOT / FIXTURE_DIR / "vacancies.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert 40 <= len(rows) <= 80
    for r in rows:
        assert len(r["snippet"]) <= SNIPPET_CHARS
        assert not contains_pii(r["snippet"])
        assert not contains_pii(r["title"])
        assert r["source_url"].startswith("https://")
        assert r["source"]
        assert "description" not in r
        assert "description_clean" not in r
    golden = (ROOT / FIXTURE_DIR / "golden.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(golden) == 10
    assert all(json.loads(g)["relevant_vacancy_ids"] for g in golden)
