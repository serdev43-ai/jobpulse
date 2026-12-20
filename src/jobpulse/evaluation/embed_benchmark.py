"""Embedding model benchmark: bge-m3 vs multilingual-e5-large on 20 meaning-level queries.

    python -m jobpulse.evaluation.embed_benchmark

Both models embed the same chunks (the live core.chunks of chunker sections_v1) and the 20
queries in evaluation/golden/embed_benchmark.jsonl (7 en, 7 uk, 6 ru). Search is exact cosine
over all chunk vectors in memory, so the comparison measures the models, not the index. Each
query keeps its top 10 distinct vacancies; we report hit@5, recall@10 and MRR@10 overall and per
language, plus embedding throughput and query latency on this machine (CPU).

Passage vectors are stored in core.embedding_cache under each model id, so a rerun only embeds
the queries, and the e5 vectors are ready if the index ever switches models (runbook: blue/green
reindex). The same 20 queries are also run through fulltext / vector / hybrid with the live
bge-m3 index, because these queries are paraphrases rather than tool names.

Writes evaluation/reports/embed_benchmark_<date>.json and the EMBED_BENCHMARK block in
docs/evaluation.md.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import psycopg

from jobpulse.config import get_settings
from jobpulse.embeddings.chunking import CHUNKER_VERSION
from jobpulse.embeddings.embedder import (
    BgeM3OnnxEmbedder,
    E5LargeOnnxEmbedder,
    Vectors,
    _OnnxEmbedder,
)
from jobpulse.embeddings.index import to_pgvector
from jobpulse.evaluation.rag_fixture import read_jsonl
from jobpulse.evaluation.retrieval_eval import evaluate
from jobpulse.evaluation.retrieval_metrics import (
    dedupe,
    hit_at_k,
    recall_at_k,
    reciprocal_rank,
    summarize,
)
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)

QUERIES = Path("evaluation/golden/embed_benchmark.jsonl")
REPORTS = Path("evaluation/reports")
DOC = Path("docs/evaluation.md")
START, END = "<!-- EMBED_BENCHMARK:START -->", "<!-- EMBED_BENCHMARK:END -->"

CHUNKS_SQL = """
SELECT chunk_id, vacancy_id, chunk_hash, title_line || E'\\n' || text
FROM core.chunks WHERE chunker_version = %s ORDER BY chunk_id
"""


def _parse_vector(text: str) -> list[float]:
    return [float(x) for x in text.strip("[]").split(",")]


def passage_vectors(
    conn: psycopg.Connection[Any], embedder: _OnnxEmbedder, hashes: list[str], texts: list[str]
) -> tuple[Vectors, dict[str, float]]:
    """Cached vectors first; embed and cache the rest. Returns vectors in `hashes` order."""
    cached = {
        h: _parse_vector(v)
        for h, v in conn.execute(
            "SELECT chunk_hash, embedding::text FROM core.embedding_cache "
            "WHERE embed_model_id = %s AND chunk_hash = ANY(%s)",
            (embedder.model_id, hashes),
        ).fetchall()
    }
    todo = [(h, t) for h, t in dict(zip(hashes, texts, strict=True)).items() if h not in cached]
    stats = {"cached": float(len(cached)), "embedded": float(len(todo)), "seconds": 0.0}
    if todo:
        t0 = time.perf_counter()
        vecs = embedder.embed([t for _, t in todo])
        stats["seconds"] = round(time.perf_counter() - t0, 1)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO core.embedding_cache (chunk_hash, embed_model_id, embedding) "
                "VALUES (%s, %s, %s::vector) ON CONFLICT DO NOTHING",
                [
                    (h, embedder.model_id, to_pgvector(v))
                    for (h, _), v in zip(todo, vecs, strict=True)
                ],
            )
        conn.commit()
        cached.update({h: list(map(float, v)) for (h, _), v in zip(todo, vecs, strict=True)})
    return np.asarray([cached[h] for h in hashes], dtype=np.float32), stats


def score_model(
    embedder: _OnnxEmbedder,
    queries: list[dict[str, Any]],
    chunk_vacancy: list[str],
    chunk_vecs: Vectors,
) -> dict[str, Any]:
    embedder.embed_query(["warm-up"])  # load the ONNX session outside the timing
    t0 = time.perf_counter()
    qv = np.vstack([embedder.embed_query([q["question"]]) for q in queries])
    per_query_ms = (time.perf_counter() - t0) * 1000 / len(queries)
    sims = qv @ chunk_vecs.T
    overall: list[dict[str, float]] = []
    by_lang: dict[str, list[dict[str, float]]] = defaultdict(list)
    detail = []
    for q, row in zip(queries, sims, strict=True):
        order = np.argsort(-row, kind="stable")
        ranking = dedupe([chunk_vacancy[i] for i in order])[:10]
        rel = set(q["relevant_vacancy_ids"])
        m = {
            "hit@5": hit_at_k(ranking, rel, 5),
            "recall@10": recall_at_k(ranking, rel, 10),
            "mrr@10": reciprocal_rank(ranking, rel, 10),
        }
        overall.append(m)
        by_lang[q["lang"]].append(m)
        detail.append({"id": q["id"], **{k: round(v, 4) for k, v in m.items()}})
    return {
        "model_id": embedder.model_id,
        "metrics": summarize(overall),
        "by_lang": {k: summarize(v) | {"n": len(v)} for k, v in sorted(by_lang.items())},
        "query_embed_ms": round(per_query_ms, 1),
        "per_query": detail,
    }


def run(database_url: str | None = None) -> dict[str, Any]:
    s = get_settings()
    url = database_url or s.database_url
    queries = read_jsonl(QUERIES)
    models: list[_OnnxEmbedder] = [
        BgeM3OnnxEmbedder(s.embed_cache_dir, local_only=True),
        E5LargeOnnxEmbedder(s.embed_cache_dir, local_only=True),
    ]
    report: dict[str, Any] = {"n_queries": len(queries), "chunker_version": CHUNKER_VERSION}
    with psycopg.connect(url) as conn:
        rows = conn.execute(CHUNKS_SQL, (CHUNKER_VERSION,)).fetchall()
        report["n_chunks"] = len(rows)
        report["n_vacancies"] = len({r[1] for r in rows})
        chunk_vacancy = [r[1] for r in rows]
        results = []
        for emb in models:
            vecs, stats = passage_vectors(conn, emb, [r[2] for r in rows], [r[3] for r in rows])
            res = score_model(emb, queries, chunk_vacancy, vecs)
            res["passages"] = stats
            log.info("embed_benchmark.model", model_id=emb.model_id, **res["metrics"])
            results.append(res)
        report["models"] = results
        report["modes_bge_m3"] = evaluate(conn, models[0], queries)
    report["generated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return report


def to_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"{report['n_queries']} queries (7 en, 7 uk, 6 ru) over {report['n_vacancies']} "
        f"vacancies / {report['n_chunks']} chunks, exact cosine search, top 10 distinct vacancies.",
        "",
        "| model | hit@5 | recall@10 | MRR@10 | recall@10 en | uk | ru | query embed, ms |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["models"]:
        m, bl = r["metrics"], r["by_lang"]
        lang = [f"{bl[k]['recall@10']:.3f}" if k in bl else "—" for k in ("en", "uk", "ru")]
        lines.append(
            f"| {r['model_id']} | {m['hit@5']:.3f} | {m['recall@10']:.3f} | {m['mrr@10']:.3f} | "
            + " | ".join(lang)
            + f" | {r['query_embed_ms']} |"
        )
    modes = report["modes_bge_m3"]["metrics"]
    lines += [
        "",
        "Same 20 queries through the live index (bge-m3), by retrieval mode:",
        "",
        "| mode | hit@5 | recall@10 | MRR@10 |",
        "|---|---|---|---|",
    ]
    for mode, m in modes.items():
        lines.append(f"| {mode} | {m['hit@5']:.3f} | {m['recall@10']:.3f} | {m['mrr@10']:.3f} |")
    lines.append(f"\nGenerated {report['generated_at']}.")
    return "\n".join(lines)


def update_doc(markdown: str, path: Path = DOC) -> None:
    text = path.read_text(encoding="utf-8")
    if START in text and END in text:
        pre, rest = text.split(START, 1)
        _, post = rest.split(END, 1)
        path.write_text(f"{pre}{START}\n{markdown}\n{END}{post}", encoding="utf-8")


def main() -> None:
    configure_logging()
    report = run()
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"embed_benchmark_{datetime.now(UTC):%Y-%m-%d}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md = to_markdown(report)
    update_doc(md)
    print(md)


if __name__ == "__main__":
    main()
