"""Demo snapshot: complete file set, public-safe content, same shapes as the API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.serving import queries as q
from jobpulse.serving.demo_export import DemoExportError, _check_public, export_demo
from tests.conftest import reset_database
from tests.integration.marts import build_fixture_marts

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def test_export_writes_every_file_the_ui_reads(test_database_url: str, tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url, rate_limit_rps=1000, http_cache_dir=None,
        http_backoff_s=0.01, ingest_lookback_days=3650, dlt_pipelines_dir=str(tmp_path / "dlt"),
        llm_provider="rules", embed_provider="hashing", log_json=False,
    )  # fmt: skip
    reset_database(test_database_url)
    build_fixture_marts(settings, tmp_path)
    build_index(settings, embedder=HashingEmbedder(), database_url=test_database_url)
    out = tmp_path / "demo"
    (out).mkdir()
    (out / "old.json").write_text("{}")

    stats = export_demo(settings, HashingEmbedder(), out, search_examples=("python",),
                        ask_examples=("Which vacancies need Python?",))  # fmt: skip

    names = {p.name for p in out.glob("*.json")}
    assert names == {
        "meta.json", "trends_ALL.json", "trends_UA.json", "trends_EU_REMOTE.json",
        "cooccurrence.json", "salaries.json", "junior_share.json", "ai_share.json",
        "search.json", "ask.json",
    }  # fmt: skip
    assert stats.files == len(names)
    meta = json.loads((out / "meta.json").read_text())
    assert meta["search_examples"] == ["python"]
    q.SkillTrends.model_validate_json((out / "trends_ALL.json").read_text())
    search = json.loads((out / "search.json").read_text())
    result = q.SearchResult.model_validate(search["python"])
    assert result.items
    assert all(len(i.snippet) <= 301 for i in result.items)
    ask = json.loads((out / "ask.json").read_text())["Which vacancies need Python?"]
    assert ask["citations"]
    assert "trace_id" not in ask


def test_check_public_rejects_long_or_contact_snippets() -> None:
    _check_public({"ok.json": {"items": [{"snippet": "dbt, Snowflake"}]}})
    with pytest.raises(DemoExportError, match="longer"):
        _check_public({"a.json": {"snippet": "x" * 400}})
    with pytest.raises(DemoExportError, match="contact"):
        _check_public({"b.json": [{"snippet": "write to hr@example.com"}]})
