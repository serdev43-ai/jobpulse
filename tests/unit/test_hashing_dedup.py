from datetime import UTC, datetime, timedelta

import pytest

from jobpulse.clean.dedup import dedup_key, group_duplicates
from jobpulse.clean.hashing import content_hash, sha256_hex, vacancy_id

pytestmark = pytest.mark.unit


def test_vacancy_id_is_deterministic_and_source_scoped() -> None:
    assert vacancy_id("dou", "1") == vacancy_id("dou", "1")
    assert vacancy_id("dou", "1") != vacancy_id("djinni", "1")
    assert len(vacancy_id("dou", "1")) == 64


def test_sha256_parts_are_separated() -> None:
    assert sha256_hex("ab", "c") != sha256_hex("a", "bc")


def test_content_hash_ignores_title_whitespace_only() -> None:
    assert content_hash("Data  Engineer ", "text") == content_hash("Data Engineer", "text")
    assert content_hash("Data Engineer", "text") != content_hash("Data Engineer", "text 2")


def test_dedup_key_strips_legal_suffix_and_punctuation() -> None:
    assert dedup_key("Acme, Inc.", "Senior Data Engineer!") == dedup_key(
        "ACME", "Senior Data Engineer"
    )
    assert dedup_key(None, "Data Engineer") == "data engineer"


def test_group_duplicates_picks_earliest_as_canonical() -> None:
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    first_seen = {"a": t0 + timedelta(days=2), "b": t0, "c": t0 + timedelta(days=1), "d": t0}
    groups = group_duplicates(first_seen, [("a", "b"), ("b", "c")])
    assert groups["a"] == ("b", False)
    assert groups["b"] == ("b", True)
    assert groups["c"] == ("b", False)
    assert groups["d"] == ("d", True)


def test_group_duplicates_tie_breaks_on_id_and_ignores_unknown_ids() -> None:
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    groups = group_duplicates({"y": t0, "x": t0}, [("x", "y"), ("x", "zzz")])
    assert groups == {"x": ("x", True), "y": ("x", False)}
