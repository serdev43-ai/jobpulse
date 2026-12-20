"""Langfuse tracing end to end, without a Langfuse server.

The real SDK runs with an in-memory OpenTelemetry exporter: we check span names, nesting into
one trace, that the trace id lands in core.llm_calls, and that PII never leaves in a span.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

from jobpulse.config import Settings
from jobpulse.embeddings.embedder import HashingEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.base import Message
from jobpulse.extraction.providers.fake import FakeProvider
from jobpulse.obs.tracing import Tracer, build_tracer, set_tracer
from jobpulse.retrieval.rag import ask
from tests.integration.test_ingestion import _ingest_all
from tests.integration.vacancy_seed import seed_vacancies

pytestmark = pytest.mark.integration


@pytest.fixture
def traced(test_settings: Settings) -> Iterator[tuple[Tracer, InMemorySpanExporter]]:
    exporter = InMemorySpanExporter()
    settings = test_settings.model_copy(
        update={
            # The SDK keeps one client per public key; a fresh key gives a fresh exporter.
            "langfuse_public_key": SecretStr(f"pk-lf-test-{uuid.uuid4().hex[:8]}"),
            "langfuse_secret_key": SecretStr("sk-lf-test"),  # pragma: allowlist secret
            "langfuse_host": "http://127.0.0.1:9",  # nothing listens; spans stay in memory
        }
    )
    tracer = build_tracer(
        settings, span_exporter=exporter, tracer_provider=TracerProvider(), flush_at=1
    )
    assert tracer.enabled
    set_tracer(tracer)
    yield tracer, exporter
    set_tracer(None)
    tracer.client.shutdown()


def _spans(exporter: InMemorySpanExporter) -> dict[str, list[str]]:
    by_trace: dict[str, list[str]] = {}
    for span in exporter.get_finished_spans():
        assert span.context is not None
        by_trace.setdefault(format(span.context.trace_id, "032x"), []).append(span.name)
    return by_trace


def test_rag_request_is_one_trace_linked_to_llm_calls(
    clean_db: str,
    test_settings: Settings,
    traced: tuple[Tracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = traced
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    fake = FakeProvider(["Acme needs Airflow and dbt [1]."])
    answer = ask(
        "Airflow dbt data engineer, write to olena.p@ukr.net",
        settings=test_settings,
        embedder=emb,
        provider=fake,
        database_url=clean_db,
        run_id="trace-run",
        tracer=tracer,
    )
    assert answer.trace_id is not None
    traces = _spans(exporter)
    assert set(traces[answer.trace_id]) >= {
        "rag_request",
        "embed_query",
        "retrieve_fulltext",
        "retrieve_vector",
        "rrf_fuse",
        "generate_answer",
        "citation_check",
    }
    with psycopg.connect(clean_db) as conn:
        ids = conn.execute(
            "SELECT DISTINCT trace_id FROM core.llm_calls WHERE run_id = 'trace-run'"
        ).fetchall()
    assert ids == [(answer.trace_id,)]
    exported = json.dumps([dict(s.attributes or {}) for s in exporter.get_finished_spans()])
    assert "olena.p@ukr.net" not in exported
    assert "[EMAIL]" in exported


def test_tracing_off_keeps_answers_identical(
    clean_db: str, test_settings: Settings, traced: tuple[Tracer, InMemorySpanExporter]
) -> None:
    """The traced path (step-by-step retrieval) returns the same hits as the SQL path."""
    tracer, _ = traced
    seed_vacancies(clean_db)
    emb = HashingEmbedder()
    build_index(test_settings, embedder=emb, database_url=clean_db)
    kwargs = {"settings": test_settings, "embedder": emb, "database_url": clean_db}
    on = ask("Kubernetes PyTorch models", tracer=tracer, **kwargs)  # type: ignore[arg-type]
    off = ask("Kubernetes PyTorch models", tracer=Tracer(None), **kwargs)  # type: ignore[arg-type]
    assert off.trace_id is None
    assert [r["chunk_id"] for r in on.retrieval] == [r["chunk_id"] for r in off.retrieval]
    assert on.answer == off.answer


def test_extraction_trace_per_vacancy_with_attempts(
    clean_db: str, test_settings: Settings, traced: tuple[Tracer, InMemorySpanExporter]
) -> None:
    _, exporter = traced
    _ingest_all(test_settings)

    def responder(messages: list[Message]) -> str:
        if any(m["role"] == "assistant" for m in messages):
            return json.dumps({"skills": ["Python"], "seniority": "senior"})
        return "not json"

    stats = asyncio.run(
        run_extraction(settings=test_settings, provider=FakeProvider(responder), limit=2)
    )
    assert stats.ok == 2
    traces = _spans(exporter)
    assert len(traces) == 2
    for names in traces.values():
        assert sorted(names) == ["extract_vacancy", "generate_attempt_1", "generate_attempt_2"]
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute(
            """SELECT trace_id, count(*) FROM core.llm_calls
               WHERE purpose = 'extract' AND status IN ('ok', 'invalid') GROUP BY trace_id"""
        ).fetchall()
    assert {r[0] for r in rows} == set(traces)
    assert all(r[1] == 2 for r in rows)  # attempt 1 invalid + attempt 2 ok share one trace
