"""REST API: search, trends, salaries and grounded answers.

    uvicorn --factory jobpulse.api.app:main_app --port 8000      # or `make api`

Design notes:
* Sync endpoints (FastAPI runs them in a thread pool) over a small psycopg pool, connected as
  the read-only `jobpulse_api` role when API_DATABASE_URL is set.
* The query embedder (bge-m3, ~2 GB) loads lazily on the first search, not at import, so
  /health and the mart endpoints answer immediately after start.
* /ask is rate limited per client with a token bucket (in memory: one process, one laptop).
* /ask/stream sends Server-Sent Events: `retrieval` (sources), `token` (answer text in pieces),
  `done` (citations, check, latency). The answerer returns the full text first — real token
  streaming from Ollama is not implemented, so the stream is the finished answer in pieces.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from jobpulse import __version__
from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.embedder import Embedder, build_embedder
from jobpulse.logging import configure_logging, get_logger
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.rag import ask
from jobpulse.serving import queries as q

log = get_logger("jobpulse.api")

TAGS = [
    {"name": "search", "description": "Hybrid (full text + vector) search over vacancy chunks."},
    {"name": "trends", "description": "Weekly skill demand, co-occurrence, junior and AI shares."},
    {"name": "salaries", "description": "Salary bands (USD/month); cells with n < 5 are hidden."},
    {"name": "ask", "description": "Grounded answers with numbered citations."},
    {"name": "ops", "description": "Health."},
]


class AskRequest(BaseModel):
    question: str = Field(
        min_length=3,
        max_length=500,
        examples=["Which skills are most in demand for junior data engineers in Ukraine?"],
    )
    region: q.Region | None = None
    seniority: q.Seniority | None = None


class Citation(BaseModel):
    n: int
    vacancy_id: str
    title: str
    company: str | None
    url: str
    source: str
    published_at: str
    snippet: str


class AskResponse(BaseModel):
    question: str
    answer: str
    citations: list[Citation]
    stats: dict[str, Any] | None
    citation_check: dict[str, Any]
    retrieval: list[dict[str, Any]]
    provider: str
    model_id: str
    prompt_version: str
    embed_model_id: str
    latency_ms: int
    trace_id: str | None = None


class Health(BaseModel):
    status: str
    database: str
    ollama: str
    version: str


class TokenBucket:
    """Per-key token bucket: `rate` tokens per minute, up to `burst` saved."""

    def __init__(self, per_minute: int, burst: int) -> None:
        self.rate = per_minute / 60.0
        self.burst = float(burst)
        self._state: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, now: float | None = None) -> float:
        """0 if allowed, else seconds until the next token."""
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, last = self._state.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self._state[key] = (tokens - 1, now)
                return 0.0
            self._state[key] = (tokens, now)
            return (1 - tokens) / self.rate


class Services:
    """Process-wide resources, built once per app."""

    def __init__(self, settings: Settings, embedder: Embedder | None = None) -> None:
        self.settings = settings
        self.pool = ConnectionPool(
            settings.api_database_url or settings.database_url,
            min_size=1,
            max_size=8,
            open=False,
            kwargs={"autocommit": False},
        )
        self._embedder = embedder
        self._lock = threading.Lock()
        self.ask_bucket = TokenBucket(settings.api_ask_per_minute, settings.api_ask_burst)

    @property
    def embedder(self) -> Embedder:
        with self._lock:
            if self._embedder is None:
                s = self.settings
                self._embedder = build_embedder(
                    s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
                )
            return self._embedder


def get_conn(request: Request) -> Iterator[psycopg.Connection[Any]]:
    """One pooled connection per request (module level so FastAPI can resolve the annotation)."""
    services: Services = request.app.state.services
    with services.pool.connection() as c:
        yield c


DbConn = Annotated[psycopg.Connection[Any], Depends(get_conn)]
RegionParam = Annotated[q.Region, Query(description="ALL, UA, EU_REMOTE or OTHER")]


def create_app(settings: Settings | None = None, embedder: Embedder | None = None) -> FastAPI:
    s = settings or get_settings()
    services = Services(s, embedder)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        services.pool.open(wait=False)
        yield
        services.pool.close()

    app = FastAPI(
        title="jobpulse API",
        version=__version__,
        description="Data/AI job market: hybrid search, skill trends, salaries and grounded "
        "answers over public vacancy feeds (contacts removed; snippets ≤ 300 chars, always "
        "with a link to the original posting).",
        openapi_tags=TAGS,
        lifespan=lifespan,
    )
    app.state.services = services
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in s.api_cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

    @app.middleware("http")
    async def request_id_and_access_log(
        request: Request, call_next: Callable[[Request], Any]
    ) -> Response:
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        log.info(
            "http_request",
            request_id=rid,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
        return response

    @app.get("/health", tags=["ops"], response_model=Health)
    def health(response: Response) -> Health:
        db = "ok"
        try:
            with services.pool.connection(timeout=3) as c:
                c.execute("SELECT 1")
        except Exception as exc:
            db = f"error: {type(exc).__name__}"
            response.status_code = 503
        try:
            r = httpx.get(f"{s.ollama_base_url}/api/tags", timeout=2)
            ollama = "ok" if r.status_code == 200 else f"http {r.status_code}"
        except httpx.HTTPError:
            ollama = "unreachable (answers fall back to extractive)"
        return Health(status="ok" if db == "ok" else "degraded", database=db, ollama=ollama,
                      version=__version__)  # fmt: skip

    @app.get("/vacancies/search", tags=["search"], response_model=q.SearchResult)
    def search_vacancies(
        c: DbConn,
        q_: Annotated[
            str, Query(alias="q", min_length=2, max_length=200, examples=["dbt Airflow"])
        ],
        region: RegionParam = "ALL",
        seniority: q.Seniority | None = None,
        since: Annotated[
            datetime | None, Query(description="Published at or after (ISO 8601).")
        ] = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
        offset: Annotated[int, Query(ge=0, le=200)] = 0,
    ) -> q.SearchResult:
        return q.search_vacancies(
            c, services.embedder, q_, region=region, seniority=seniority, since=since,
            limit=limit, offset=offset, rrf_k=s.rrf_k, candidates=s.retrieval_candidates,
            ef_search=s.hnsw_ef_search,
        )  # fmt: skip

    @app.get("/trends/skills", tags=["trends"], response_model=q.SkillTrends)
    def trends_skills(
        c: DbConn,
        region: RegionParam = "ALL",
        weeks: Annotated[int, Query(ge=1, le=52)] = 8,
        top: Annotated[int, Query(ge=1, le=50)] = 15,
        skill: Annotated[str | None, Query(max_length=80)] = None,
    ) -> q.SkillTrends:
        return q.skill_trends(c, region=region, weeks=weeks, top=top, skill=skill)

    @app.get("/trends/cooccurrence", tags=["trends"], response_model=q.Cooccurrence)
    def trends_cooccurrence(
        c: DbConn,
        skill: Annotated[str, Query(min_length=1, max_length=80, examples=["dbt"])],
        period: Annotated[str, Query(pattern="^(all_time|last_28d)$")] = "all_time",
        limit: Annotated[int, Query(ge=1, le=50)] = 15,
    ) -> q.Cooccurrence:
        found = q.cooccurrence(c, skill, period=period, limit=limit)
        if found is None:
            raise HTTPException(404, f"unknown skill {skill!r}; see /skills")
        return found

    @app.get("/trends/junior-share", tags=["trends"], response_model=q.ShareSeries)
    def trends_junior(c: DbConn, region: q.Region | None = None) -> q.ShareSeries:
        return q.junior_share(c, region)

    @app.get("/trends/ai-skills", tags=["trends"], response_model=q.ShareSeries)
    def trends_ai(c: DbConn, region: q.Region | None = None) -> q.ShareSeries:
        return q.ai_skill_share(c, region)

    @app.get("/skills", tags=["trends"], response_model=list[q.Skill])
    def list_skills(c: DbConn) -> list[q.Skill]:
        return q.skills(c)

    @app.get("/salaries", tags=["salaries"], response_model=q.SalaryBands)
    def salaries(
        c: DbConn,
        seniority: q.Seniority | None = None,
        skill: Annotated[str | None, Query(max_length=80)] = None,
    ) -> q.SalaryBands:
        return q.salary_bands(c, seniority=seniority, skill=skill)

    def rate_limited(request: Request) -> None:
        key = request.client.host if request.client else "unknown"
        wait = services.ask_bucket.take(key)
        if wait > 0:
            raise HTTPException(
                429, "too many questions; try again shortly",
                headers={"Retry-After": str(max(1, round(wait)))},
            )  # fmt: skip

    def run_ask(body: AskRequest) -> AskResponse:
        filters = Filters(region=body.region if body.region != "ALL" else None,
                          seniority=body.seniority)  # fmt: skip
        answer = ask(
            body.question,
            settings=s,
            embedder=services.embedder,
            filters=filters,
            database_url=s.api_database_url or s.database_url,
            run_id=f"api-{uuid.uuid4().hex[:12]}",
        )
        data = asdict(answer)
        data.pop("input_tokens", None)
        data.pop("output_tokens", None)
        return AskResponse(**data)

    @app.post(
        "/ask",
        tags=["ask"],
        response_model=AskResponse,
        dependencies=[Depends(rate_limited)],
        responses={429: {"description": "Rate limited; see Retry-After."}},
    )
    def ask_endpoint(body: AskRequest) -> AskResponse:
        return run_ask(body)

    @app.post(
        "/ask/stream",
        tags=["ask"],
        dependencies=[Depends(rate_limited)],
        response_class=StreamingResponse,
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "SSE: retrieval, token…, done",
            }
        },
    )
    def ask_stream(body: AskRequest) -> StreamingResponse:
        def events() -> Iterator[str]:
            try:
                result = run_ask(body)
            except Exception as exc:
                log.exception("ask_stream_failed")
                yield sse("error", {"message": type(exc).__name__})
                return
            yield sse("retrieval", {"retrieval": result.retrieval})
            for piece in split_tokens(result.answer):
                yield sse("token", {"text": piece})
            final = result.model_dump(exclude={"answer", "retrieval"})
            yield sse("done", final)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})  # fmt: skip

    return app


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def split_tokens(text: str, size: int = 24) -> list[str]:
    """Answer text in small pieces on word boundaries; joined back they equal the text exactly."""
    pieces: list[str] = []
    current = ""
    for tok in re.findall(r"\S+|\s+", text):
        if current.strip() and len(current) + len(tok) > size and not tok.isspace():
            pieces.append(current)
            current = tok
        else:
            current += tok
    if current:
        pieces.append(current)
    return pieces


def main_app() -> FastAPI:
    """uvicorn factory: settings from the environment, JSON logs."""
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    return create_app(s)
