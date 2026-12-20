"""Retrieval evaluation: fulltext-only vs vector-only vs hybrid on the golden questions.

    python -m jobpulse.evaluation.retrieval_eval             # dev DB, bge-m3, full golden set
    python -m jobpulse.evaluation.retrieval_eval --fixture   # CI: fixture + precomputed vectors

Per question, each mode returns its top 10 *distinct vacancies* (max one chunk per vacancy);
we report hit@5, recall@10 and MRR@10, overall and per language. Writes
evaluation/reports/retrieval_<dataset>_<date>.json and the table between the RETRIEVAL markers in
docs/evaluation.md. With --check, exits 1 if a metric is below evaluation/thresholds.yaml.

LLM-judged answer metrics (faithfulness etc.) are not part of this gate yet: no LLM runs here.
With Langfuse configured, each question × mode becomes an `eval_retrieval` trace carrying
hit@5 / recall@10 / mrr@10 as scores, so a regression can be opened question by question.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import yaml
from psycopg import sql

from jobpulse.config import get_settings
from jobpulse.embeddings.chunking import CHUNKER_VERSION
from jobpulse.embeddings.embedder import Embedder, PrecomputedEmbedder, build_embedder
from jobpulse.embeddings.index import build_index
from jobpulse.evaluation.rag_fixture import FIXTURE_DIR, GOLDEN_FULL, load_into, read_jsonl, to_doc
from jobpulse.evaluation.retrieval_metrics import (
    dedupe,
    hit_at_k,
    recall_at_k,
    reciprocal_rank,
    summarize,
)
from jobpulse.logging import configure_logging, get_logger
from jobpulse.migrate import migrate
from jobpulse.obs.tracing import Tracer, get_tracer
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.hybrid import Mode, search

log = get_logger(__name__)

MODES: tuple[Mode, ...] = ("fulltext", "vector", "hybrid")
REPORTS = Path("evaluation/reports")
DOC = Path("docs/evaluation.md")
THRESHOLDS = Path("evaluation/thresholds.yaml")
INIT_SQL = Path("docker/postgres/init")
START, END = "<!-- RETRIEVAL:{}:START -->", "<!-- RETRIEVAL:{}:END -->"


def evaluate(
    conn: psycopg.Connection[Any],
    embedder: Embedder,
    golden: list[dict[str, Any]],
    *,
    rrf_k: int = 60,
    candidates: int = 50,
    ef_search: int = 80,
    tracer: Tracer | None = None,
) -> dict[str, Any]:
    tr = tracer or Tracer(None)
    questions = [g for g in golden if g["relevant_vacancy_ids"]]
    vectors = embedder.embed_query([g["question"] for g in questions])
    per_mode: dict[str, list[dict[str, float]]] = defaultdict(list)
    by_lang: dict[str, dict[str, list[dict[str, float]]]] = defaultdict(lambda: defaultdict(list))
    detail: list[dict[str, Any]] = []
    for g, qv in zip(questions, vectors, strict=True):
        relevant = set(g["relevant_vacancy_ids"])
        filters = Filters(**g.get("filters", {}))
        row: dict[str, Any] = {"id": g["id"], "lang": g["lang"], "n_relevant": len(relevant)}
        for mode in MODES:
            meta = {"question_id": g["id"], "mode": mode, "embed_model_id": embedder.model_id}
            with tr.span("eval_retrieval", input={"question": g["question"]}, metadata=meta) as sp:
                hits = search(
                    conn, g["question"], qv, embedder.model_id, mode=mode, k=rrf_k,
                    candidates=candidates, max_per_vacancy=1, top_k=10, ef_search=ef_search,
                    filters=filters, engine="sql" if mode == "hybrid" else "python",
                )  # fmt: skip
                conn.rollback()  # SET LOCAL ends with the transaction
                ranking = dedupe([h.vacancy_id for h in hits])
                m = {
                    "hit@5": hit_at_k(ranking, relevant, 5),
                    "recall@10": recall_at_k(ranking, relevant, 10),
                    "mrr@10": reciprocal_rank(ranking, relevant, 10),
                }
                sp.update(output={"ranking": ranking[:10]})
                for name, value in m.items():
                    tr.score(sp.trace_id, name, value, comment=f"{g['id']} {mode}")
            per_mode[mode].append(m)
            by_lang[g["lang"]][mode].append(m)
            row[mode] = {k: round(v, 4) for k, v in m.items()}
        detail.append(row)
    return {
        "n_questions": len(questions),
        "n_skipped_no_relevant": len(golden) - len(questions),
        "n_verified_by_owner": sum(1 for g in questions if g.get("verified_by_owner")),
        "n_reviewed_by_assistant": sum(1 for g in questions if g.get("reviewed_by") == "assistant"),
        "metrics": {mode: summarize(per_mode[mode]) for mode in MODES},
        "by_lang": {
            lang: {mode: summarize(ms[mode]) | {"n": len(ms[mode])} for mode in MODES}
            for lang, ms in sorted(by_lang.items())
        },
        "per_question": detail,
    }


def ensure_eval_database(base_url: str, suffix: str = "_eval") -> str:
    """A throw-away database next to `base_url` with extensions and migrations applied."""
    parts = urlsplit(base_url)
    name = f"{parts.path.strip('/') or 'jobpulse'}{suffix}"
    with psycopg.connect(base_url, autocommit=True) as admin:
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = parts._replace(path=f"/{name}").geturl()
    with psycopg.connect(url, autocommit=True) as conn:
        for f in sorted(INIT_SQL.glob("*.sql")):
            conn.execute(f.read_text().encode())
    migrate(url)
    return url


def run_fixture(base_url: str) -> tuple[dict[str, Any], str]:
    meta = json.loads((FIXTURE_DIR / "meta.json").read_text())
    vacancies = read_jsonl(FIXTURE_DIR / "vacancies.jsonl")
    golden = read_jsonl(FIXTURE_DIR / "golden.jsonl")
    embedder = PrecomputedEmbedder.from_npz(
        str(FIXTURE_DIR / "embeddings.npz"), meta["embed_model_id"]
    )
    url = ensure_eval_database(base_url)
    with psycopg.connect(url) as conn:
        load_into(conn, vacancies)
        conn.commit()
    build_index(embedder=embedder, database_url=url, docs=[to_doc(v) for v in vacancies])
    with psycopg.connect(url) as conn:
        return evaluate(conn, embedder, golden, tracer=get_tracer()), embedder.model_id


def run_dev(database_url: str) -> tuple[dict[str, Any], str]:
    s = get_settings()
    embedder = build_embedder(
        s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
    )
    golden = read_jsonl(GOLDEN_FULL)
    with psycopg.connect(database_url) as conn:
        known = {r[0] for r in conn.execute("SELECT DISTINCT vacancy_id FROM core.chunks")}
        for g in golden:  # vacancies archived since drafting cannot be retrieved: drop, report
            g["relevant_vacancy_ids"] = [v for v in g["relevant_vacancy_ids"] if v in known]
        return (
            evaluate(conn, embedder, golden, rrf_k=s.rrf_k, candidates=s.retrieval_candidates,
                     ef_search=s.hnsw_ef_search, tracer=get_tracer()),
            embedder.model_id,
        )  # fmt: skip


def markdown(report: dict[str, Any]) -> str:
    r = report["result"]
    labels = (
        f"{r['n_verified_by_owner']}/{r['n_questions']} questions verified by the owner"
        if r["n_verified_by_owner"]
        else "rule-based draft labels, not yet verified by the owner"
    )
    if r.get("n_reviewed_by_assistant"):
        labels += f"; {r['n_reviewed_by_assistant']} reviewed and corrected by the assistant"
    lines = [
        f"_{report['generated_at'][:10]} · dataset `{report['dataset']}` · {r['n_questions']} questions"
        f" · embeddings `{report['embed_model_id']}` · chunker `{report['chunker_version']}` · {labels}_",
        "",
        "| mode | hit@5 | recall@10 | MRR@10 |",
        "|---|---|---|---|",
    ]
    for mode, m in r["metrics"].items():
        lines.append(f"| {mode} | {m['hit@5']:.3f} | {m['recall@10']:.3f} | {m['mrr@10']:.3f} |")
    lines += [
        "",
        "| lang | n | fulltext recall@10 | vector recall@10 | hybrid recall@10 |",
        "|---|---|---|---|---|",
    ]
    for lang, ms in r["by_lang"].items():
        lines.append(
            f"| {lang} | {ms['hybrid']['n']} | {ms['fulltext']['recall@10']:.3f} | "
            f"{ms['vector']['recall@10']:.3f} | {ms['hybrid']['recall@10']:.3f} |"
        )
    return "\n".join(lines)


def update_doc(dataset: str, text: str) -> None:
    start, end = START.format(dataset.upper()), END.format(dataset.upper())
    doc = DOC.read_text(encoding="utf-8")
    if start not in doc:
        return
    head, rest = doc.split(start, 1)
    _, tail = rest.split(end, 1)
    DOC.write_text(f"{head}{start}\n{text}\n{end}{tail}", encoding="utf-8")


def check(report: dict[str, Any], thresholds_path: Path = THRESHOLDS) -> list[str]:
    limits = yaml.safe_load(thresholds_path.read_text()).get(report["dataset"], {})
    failures = []
    for mode, metrics in limits.items():
        for metric, minimum in metrics.items():
            got = report["result"]["metrics"][mode][metric]
            if got < minimum:
                failures.append(f"{report['dataset']} {mode} {metric} = {got:.3f} < {minimum}")
    return failures


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Retrieval evaluation (fulltext vs vector vs hybrid)."
    )
    parser.add_argument("--fixture", action="store_true", help="CI fixture instead of the dev DB")
    parser.add_argument("--check", action="store_true", help="fail on regression (thresholds.yaml)")
    parser.add_argument("--no-doc", action="store_true", help="do not touch docs/evaluation.md")
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    dataset = "fixture" if args.fixture else "dev"
    result, model_id = run_fixture(s.database_url) if args.fixture else run_dev(s.database_url)
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": dataset,
        "embed_model_id": model_id,
        "chunker_version": CHUNKER_VERSION,
        "rrf_k": s.rrf_k,
        "result": result,
    }
    get_tracer().flush()
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"retrieval_{dataset}_{report['generated_at'][:10]}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    table = markdown(report)
    if not args.no_doc:
        update_doc(dataset, table)
    print(table)
    log.info("retrieval_eval_done", dataset=dataset, report=str(out))
    if args.check:
        failures = check(report)
        for f in failures:
            log.error("retrieval_regression", detail=f)
        if failures:
            sys.exit(1)


if __name__ == "__main__":
    main()
