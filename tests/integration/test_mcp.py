"""MCP server through the SDK's in-process client, on the fixture marts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from mcp.client.client import Client

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.mcp_server.server import build_server
from tests.conftest import reset_database
from tests.integration.marts import build_fixture_marts

pytestmark = [pytest.mark.integration, pytest.mark.slow, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="module")
def mcp_settings(test_database_url: str, tmp_path_factory: pytest.TempPathFactory) -> Settings:
    work: Path = tmp_path_factory.mktemp("mcp")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url,
        rate_limit_rps=1000,
        http_cache_dir=None,
        http_backoff_s=0.01,
        ingest_lookback_days=3650,
        dlt_pipelines_dir=str(work / "dlt"),
        llm_provider="rules",
        embed_provider="hashing",
        log_json=False,
    )
    reset_database(test_database_url)
    build_fixture_marts(settings, work)
    build_index(settings, embedder=HashingEmbedder(), database_url=test_database_url)
    return settings


async def _call(settings: Settings, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    async with Client(build_server(settings, embedder=HashingEmbedder())) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    if result.structured_content is not None:
        return dict(result.structured_content)
    return dict(json.loads(result.content[0].text))  # type: ignore[union-attr]


async def test_lists_four_read_only_tools(mcp_settings: Settings) -> None:
    async with Client(build_server(mcp_settings, embedder=HashingEmbedder())) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {
        "search_vacancies", "skill_trends", "salary_stats", "ask_job_market",
    }  # fmt: skip
    for t in tools:
        assert t.description
        assert t.annotations is not None
        assert t.annotations.read_only_hint is True


async def test_search_caps_limit_and_attributes(mcp_settings: Settings) -> None:
    out = await _call(mcp_settings, "search_vacancies", {"query": "data engineer", "limit": 500})
    assert 0 < len(out["items"]) <= 20
    for item in out["items"]:
        assert item["url"].startswith("http")
        assert item["source"]
        assert len(item["snippet"]) <= 301


async def test_trends_and_salary_tools(mcp_settings: Settings) -> None:
    trends = await _call(mcp_settings, "skill_trends", {"top": 3})
    assert len(trends["skills"]) <= 3
    one = await _call(mcp_settings, "skill_trends", {"skill": trends["skills"][0]["skill_id"]})
    assert one["often_together_with"]["skill_id"] == trends["skills"][0]["skill_id"]
    salary = await _call(mcp_settings, "salary_stats", {})
    assert all(b["n"] >= 5 for b in salary["bands"])


async def test_ask_returns_citations(mcp_settings: Settings) -> None:
    out = await _call(mcp_settings, "ask_job_market", {"question": "Which vacancies need Python?"})
    assert out["citations"]
    assert all(c["url"].startswith("http") for c in out["citations"])
