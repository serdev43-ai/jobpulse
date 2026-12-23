"""Static snapshot for the GitHub Pages demo (frontend built with VITE_DEMO=1).

    uv run python -m jobpulse.serving.demo_export            # or `make demo-export`

Writes `frontend/public/demo/*.json` with the same models the API returns, so the UI code is
identical in both modes. Search and Ask cannot run without a backend, so the snapshot holds
recorded results for a few example queries and says so in the UI.

What is published (docs/sources.md): titles, companies, links,
dates, snippets ≤ 300 characters, our own aggregates. No full descriptions. A final scan
rejects the export if any email / phone / messenger handle pattern slipped through.
"""

from __future__ import annotations

import argparse
import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from jobpulse.clean.pii import redact
from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.embedder import Embedder, build_embedder, precompute_queries
from jobpulse.logging import configure_logging, get_logger
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.rag import ask
from jobpulse.serving import queries as q

log = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = ROOT / "frontend" / "public" / "demo"
REGIONS = ("ALL", "UA", "EU_REMOTE")
SEARCH_EXAMPLES = (
    "dbt Snowflake",
    "Airflow Kafka streaming",
    "LLM RAG vector database",
    "junior data analyst SQL",
    "Databricks PySpark Azure",
)
ASK_EXAMPLES = (
    "Which skills are most in demand for data engineers in Ukraine?",
    "Which skills should a junior data engineer learn for remote EU roles?",
    "Which vacancies ask for LLM or RAG experience?",
)
MAX_SNIPPET = 301  # 300 characters + an ellipsis


class DemoExportError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExportStats:
    files: int
    vacancies: int
    bytes: int


def _dump(path: Path, data: Any) -> int:
    text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True, default=str) + "\n"
    path.write_text(text, encoding="utf-8")
    return len(text.encode())


def _check_public(payloads: dict[str, Any]) -> None:
    """Refuse to publish long text or anything the PII redactor would still change."""
    for name, data in payloads.items():
        for match in re.finditer(
            r'"snippet": "((?:[^"\\]|\\.)*)"', json.dumps(data, ensure_ascii=False)
        ):
            snippet = json.loads(f'"{match.group(1)}"')
            if len(snippet) > MAX_SNIPPET:
                raise DemoExportError(f"{name}: snippet longer than 300 characters")
            if redact(snippet) != snippet:
                raise DemoExportError(f"{name}: snippet contains contact details")


def export_demo(
    settings: Settings,
    embedder: Embedder,
    out_dir: Path = DEFAULT_OUT,
    *,
    search_examples: tuple[str, ...] = SEARCH_EXAMPLES,
    ask_examples: tuple[str, ...] = ASK_EXAMPLES,
) -> ExportStats:
    dsn = settings.api_database_url or settings.database_url
    payloads: dict[str, Any] = {}
    with psycopg.connect(dsn) as conn:
        trends = {r: q.skill_trends(conn, region=r, weeks=8, top=15) for r in REGIONS}
        for region, t in trends.items():
            payloads[f"trends_{region}.json"] = t.model_dump(mode="json")
        skill_ids = sorted({s.skill_id for t in trends.values() for s in t.skills})
        co = {sid: q.cooccurrence(conn, sid, limit=10) for sid in skill_ids}
        payloads["cooccurrence.json"] = {k: v.model_dump(mode="json") for k, v in co.items() if v}
        payloads["salaries.json"] = q.salary_bands(conn).model_dump(mode="json")
        payloads["junior_share.json"] = q.junior_share(conn).model_dump(mode="json")
        payloads["ai_share.json"] = q.ai_skill_share(conn).model_dump(mode="json")
        payloads["search.json"] = {
            ex.lower(): q.search_vacancies(
                conn,
                embedder,
                ex,
                limit=10,
                rrf_k=settings.rrf_k,
                candidates=settings.retrieval_candidates,
                ef_search=settings.hnsw_ef_search,
            ).model_dump(mode="json")
            for ex in search_examples
        }
        n_vacancies = conn.execute("SELECT count(*) FROM analytics.fct_vacancy").fetchone()
    answers: dict[str, Any] = {}
    for question in ask_examples:
        a = asdict(ask(question, settings=settings, embedder=embedder, filters=Filters(),
                       database_url=dsn, run_id=f"demo-{uuid.uuid4().hex[:12]}"))  # fmt: skip
        for key in ("input_tokens", "output_tokens", "trace_id"):
            a.pop(key, None)
        answers[question] = a
    payloads["ask.json"] = answers
    all_trends = trends["ALL"]
    payloads["meta.json"] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "window_start": str(all_trends.window_start) if all_trends.window_start else None,
        "window_end": str(all_trends.window_end) if all_trends.window_end else None,
        "n_vacancies": int(n_vacancies[0]) if n_vacancies else 0,
        "search_examples": list(search_examples),
        "ask_examples": list(ask_examples),
    }
    _check_public(payloads)

    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.json"):
        if stale.name not in payloads:
            stale.unlink()
    size = sum(_dump(out_dir / name, data) for name, data in payloads.items())
    stats = ExportStats(
        files=len(payloads), vacancies=payloads["meta.json"]["n_vacancies"], bytes=size
    )
    log.info("demo_exported", out_dir=str(out_dir), **asdict(stats))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    embedder = precompute_queries(
        build_embedder(s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size),
        [*SEARCH_EXAMPLES, *ASK_EXAMPLES],
    )
    export_demo(s, embedder, args.out)


if __name__ == "__main__":
    main()
