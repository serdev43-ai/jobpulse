"""MCP server: the job-market data as tools for any MCP client.

    uv run python -m jobpulse.mcp_server.server        # stdio; or `make mcp`

Tools are thin wrappers over `jobpulse.serving.queries` (the same code as the REST API), read
only, connected as the `jobpulse_api` role when API_DATABASE_URL is set. Output limits keep
tool results small enough for a model context: at most 20 vacancies, snippets ≤ 300 chars,
salary cells only with n ≥ 5. Every vacancy carries its source and URL for attribution.

Logs go to stderr (stdout is the MCP stdio channel).
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict
from typing import Any, Literal

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.embedder import Embedder, build_embedder
from jobpulse.logging import configure_logging, get_logger
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.rag import ask
from jobpulse.serving import queries as q

log = get_logger(__name__)

INSTRUCTIONS = """\
jobpulse: Data/AI engineering vacancies from public feeds (DOU, Djinni, Himalayas, Arbeitnow,
RemoteOK), Ukraine and EU-remote, updated daily. Use search_vacancies for concrete postings,
skill_trends / salary_stats for numbers, ask_job_market for a cited summary. Always show the
vacancy URL when you mention a posting. Numbers come from a small sample (about 100 vacancies a
month): say so when you quote them."""

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
MAX_VACANCIES = 20

RegionArg = Literal["ALL", "UA", "EU_REMOTE", "OTHER"]
SeniorityArg = Literal["intern", "junior", "middle", "senior", "lead"]


class _Resources:
    def __init__(self, settings: Settings, embedder: Embedder | None) -> None:
        self.settings = settings
        self._embedder = embedder
        self._lock = threading.Lock()

    @property
    def dsn(self) -> str:
        return self.settings.api_database_url or self.settings.database_url

    @property
    def embedder(self) -> Embedder:
        with self._lock:
            if self._embedder is None:
                s = self.settings
                self._embedder = build_embedder(
                    s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
                )
            return self._embedder

    def connect(self) -> psycopg.Connection[Any]:
        return psycopg.connect(self.dsn, connect_timeout=5)


def build_server(settings: Settings | None = None, embedder: Embedder | None = None) -> MCPServer:
    res = _Resources(settings or get_settings(), embedder)
    server = MCPServer(name="jobpulse", title="jobpulse job market", instructions=INSTRUCTIONS)

    @server.tool(annotations=READ_ONLY)
    def search_vacancies(
        query: str,
        region: RegionArg = "ALL",
        seniority: SeniorityArg | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Hybrid (keyword + semantic) search over vacancies. One result per vacancy with title,
        company, source, URL, publication date and a ≤300-character snippet. limit: 1–20."""
        limit = max(1, min(limit, MAX_VACANCIES))
        with res.connect() as conn:
            result = q.search_vacancies(
                conn, res.embedder, query, region=region, seniority=seniority, limit=limit,
                rrf_k=res.settings.rrf_k, candidates=res.settings.retrieval_candidates,
                ef_search=res.settings.hnsw_ef_search,
            )  # fmt: skip
        return result.model_dump(mode="json")

    @server.tool(annotations=READ_ONLY)
    def skill_trends(
        region: RegionArg = "ALL", top: int = 15, skill: str | None = None
    ) -> dict[str, Any]:
        """Most requested skills over the last 4 weeks (vacancy counts and share), change vs the
        4 weeks before in percentage points, and a weekly series. Pass `skill` (name or id, e.g.
        "dbt") for one skill. top: 1–30."""
        with res.connect() as conn:
            trends = q.skill_trends(conn, region=region, top=max(1, min(top, 30)), skill=skill)
            co = q.cooccurrence(conn, skill, limit=10) if skill else None
        out = trends.model_dump(mode="json")
        if co is not None:
            out["often_together_with"] = co.model_dump(mode="json")
        return out

    @server.tool(annotations=READ_ONLY)
    def salary_stats(
        seniority: SeniorityArg | None = None, skill: str | None = None
    ) -> dict[str, Any]:
        """Salary quartiles in USD per month (p25 / median / p75) by seniority and skill, from
        vacancies that publish a salary. Groups with fewer than 5 vacancies are not returned."""
        with res.connect() as conn:
            bands = q.salary_bands(conn, seniority=seniority, skill=skill)
        out = bands.model_dump(mode="json")
        if not bands.bands:
            out["note"] += " No group matched with n ≥ 5."
        return out

    @server.tool(annotations=READ_ONLY)
    def ask_job_market(
        question: str, region: RegionArg | None = None, seniority: SeniorityArg | None = None
    ) -> dict[str, Any]:
        """Answer a question about the job market from retrieved vacancies, with numbered
        citations [n] that map to vacancy URLs, plus the aggregate it used. Answers say when the
        vacancies do not contain the information."""
        answer = ask(
            question,
            settings=res.settings,
            embedder=res.embedder,
            filters=Filters(
                region=None if region in (None, "ALL") else region, seniority=seniority
            ),
            database_url=res.dsn,
            run_id=f"mcp-{uuid.uuid4().hex[:12]}",
        )
        data = asdict(answer)
        return {
            "answer": data["answer"],
            "citations": data["citations"],
            "stats": data["stats"],
            "grounded": data["citation_check"].get("grounded"),
            "provider": data["provider"],
            "model_id": data["model_id"],
        }

    return server


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    log.info("mcp_server_start", transport="stdio")
    build_server(s).run(transport="stdio")


if __name__ == "__main__":
    main()
