"""REST API against the fixture database (marts built by dbt, hashing embedder)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from jobpulse.api.app import create_app, split_tokens
from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from tests.conftest import reset_database
from tests.integration.marts import build_fixture_marts

pytestmark = [pytest.mark.integration, pytest.mark.slow, pytest.mark.anyio]
ORIGIN = "http://localhost:5173"


@pytest.fixture(scope="module")
def api_settings(test_database_url: str, tmp_path_factory: pytest.TempPathFactory) -> Settings:
    work = tmp_path_factory.mktemp("api")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=test_database_url,
        rate_limit_rps=1000,
        http_cache_dir=None,
        http_max_attempts=3,
        http_backoff_s=0.01,
        ingest_lookback_days=3650,
        dlt_pipelines_dir=str(work / "dlt"),
        llm_provider="rules",
        embed_provider="hashing",
        log_json=False,
        api_cors_origins=ORIGIN,
        api_ask_per_minute=1,
        api_ask_burst=2,
    )
    reset_database(test_database_url)
    build_fixture_marts(settings, work)
    build_index(settings, embedder=HashingEmbedder(), database_url=test_database_url)
    return settings


@pytest.fixture(scope="module")
def app(api_settings: Settings) -> Iterator[FastAPI]:
    application = create_app(api_settings, embedder=HashingEmbedder())
    application.state.services.pool.open(wait=True)  # ASGITransport does not run the lifespan
    yield application
    application.state.services.pool.close()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_health_and_request_id(client: httpx.AsyncClient) -> None:
    r = await client.get("/health", headers={"X-Request-ID": "abc123"})
    assert r.status_code == 200
    assert r.json()["database"] == "ok"
    assert r.headers["X-Request-ID"] == "abc123"
    assert len((await client.get("/health")).headers["X-Request-ID"]) == 16


async def test_search_returns_attributed_snippets(client: httpx.AsyncClient) -> None:
    r = await client.get("/vacancies/search", params={"q": "Python data engineer", "limit": 3})
    assert r.status_code == 200
    body = r.json()
    assert 0 < body["total_returned"] <= 3
    for item in body["items"]:
        assert item["url"].startswith("http")
        assert item["source"] in {"dou", "djinni", "himalayas", "arbeitnow", "remoteok"}
        assert len(item["snippet"]) <= 301
    ids = [i["vacancy_id"] for i in body["items"]]
    assert len(ids) == len(set(ids))  # one row per vacancy
    page2 = (await client.get("/vacancies/search", params={"q": "Python data engineer",
                                                           "limit": 3, "offset": 3})).json()  # fmt: skip
    assert not set(ids) & {i["vacancy_id"] for i in page2["items"]}


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"q": "x"}, 422),
        ({"q": "python", "limit": 51}, 422),
        ({"q": "python", "region": "MARS"}, 422),
        ({"q": "python", "seniority": "god"}, 422),
    ],
)
async def test_search_validates_input(
    client: httpx.AsyncClient, params: dict[str, object], status: int
) -> None:
    assert (await client.get("/vacancies/search", params=params)).status_code == status


async def test_trend_and_salary_endpoints(client: httpx.AsyncClient) -> None:
    trends = (await client.get("/trends/skills", params={"top": 5})).json()
    assert 0 < len(trends["skills"]) <= 5
    counts = [s["n_last_4w"] for s in trends["skills"]]
    assert counts == sorted(counts, reverse=True)
    top = trends["skills"][0]["skill_id"]
    co = await client.get("/trends/cooccurrence", params={"skill": top})
    assert co.status_code == 200
    assert co.json()["skill_id"] == top
    assert (
        await client.get("/trends/cooccurrence", params={"skill": "cobol-9000"})
    ).status_code == 404
    for path in ("/trends/junior-share", "/trends/ai-skills"):
        series = (await client.get(path)).json()
        assert series["definition"]
        assert all(p["n"] <= p["total_vacancies"] for p in series["points"])
    bands = (await client.get("/salaries")).json()
    assert all(b["n"] >= bands["min_n"] for b in bands["bands"])
    assert len((await client.get("/skills")).json()) > 50


async def test_ask_cites_sources_and_is_rate_limited(client: httpx.AsyncClient) -> None:
    body = {"question": "Which vacancies need Python and SQL?"}
    first = await client.post("/ask", json=body)
    assert first.status_code == 200
    answer = first.json()
    assert answer["citations"]
    assert answer["citation_check"]["invalid"] == []
    stream = await client.post("/ask/stream", json=body)
    events = [
        (block.split("\n")[0].removeprefix("event: "), json.loads(block.split("\n")[1][6:]))
        for block in stream.text.strip().split("\n\n")
    ]
    names = [e for e, _ in events]
    assert names[0] == "retrieval"
    assert names[-1] == "done"
    assert "".join(d["text"] for e, d in events if e == "token") == answer["answer"]
    assert events[-1][1]["citations"] == answer["citations"]
    limited = await client.post("/ask", json=body)  # burst of 2 used up
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
    assert (await client.post("/ask", json={"question": "x"})).status_code in (422, 429)


async def test_cors_allows_only_the_frontend(client: httpx.AsyncClient) -> None:
    ok = await client.get("/health", headers={"Origin": ORIGIN})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN
    other = await client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_reader_role_cannot_see_raw_or_write(
    test_database_url: str, api_settings: Settings
) -> None:
    with psycopg.connect(test_database_url) as conn:

        def can(obj: str, priv: str) -> bool:
            row = conn.execute(
                "SELECT has_table_privilege('jobpulse_reader', %s, %s)", (obj, priv)
            ).fetchone()
            return bool(row and row[0])

        assert can("core.chunks", "SELECT")
        assert can("analytics.fct_vacancy", "SELECT")
        assert can("core.llm_calls", "INSERT")
        assert not can("core.extractions", "SELECT")
        assert not can("core.vacancies", "DELETE")
        assert not can("raw_dou.jobs", "SELECT")


def test_split_tokens_round_trips() -> None:
    for text in ("SQL 60 (80%), Python 59 (79%) [S1]. See [1] and [2].", "a  b\n- c   [4]", ""):
        assert "".join(split_tokens(text, size=8)) == text


def test_openapi_json_is_committed_and_current() -> None:
    from scripts.export_openapi import OUT, schema

    assert Path(OUT).read_text(encoding="utf-8") == schema(), "run `make openapi`"
