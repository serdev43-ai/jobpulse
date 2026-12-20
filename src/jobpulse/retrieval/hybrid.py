"""Hybrid retrieval: full text + vector candidates fused with Reciprocal Rank Fusion.

    score(chunk) = Σ_retrievers 1 / (k + rank_retriever(chunk)),   k = 60 by default

Why RRF: it fuses *ranks*, so BM25-like ts_rank_cd scores and cosine similarities never have to
be put on one scale (no tuning of weights per query type), and a chunk found by both retrievers
beats one found by a single retriever unless the latter ranks much higher. k damps the head:
with k=60 rank 1 vs rank 5 differ by only ~6%.

Diversity: at most `max_per_vacancy` chunks of one vacancy survive, so one long posting cannot
fill the whole context.

The fusion exists twice: one SQL statement (what production runs — one round trip) and a Python
function (readable, unit-tested). An integration test asserts both return the same list.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import psycopg

from jobpulse.embeddings.embedder import Vectors
from jobpulse.embeddings.index import to_pgvector
from jobpulse.obs.tracing import Tracer
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.fulltext import FULLTEXT_CTE, fulltext_search, tsquery_text
from jobpulse.retrieval.vector import VECTOR_CTE, set_search_params, vector_search

Mode = Literal["hybrid", "fulltext", "vector"]


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    vacancy_id: str
    score: float
    ft_rank: int | None = None
    vec_rank: int | None = None


def rrf_fuse(
    ranked: dict[str, Sequence[tuple[str, str, int]]],
    *,
    k: int = 60,
    max_per_vacancy: int = 2,
    top_k: int = 8,
) -> list[Hit]:
    """Fuse ranked lists {retriever: [(chunk_id, vacancy_id, rank)]} (rank starts at 1)."""
    scores: dict[str, float] = defaultdict(float)
    vacancy: dict[str, str] = {}
    ranks: dict[str, dict[str, int]] = defaultdict(dict)
    for name, rows in ranked.items():
        for chunk_id, vacancy_id, rank in rows:
            scores[chunk_id] += 1.0 / (k + rank)
            vacancy[chunk_id] = vacancy_id
            ranks[chunk_id][name] = rank
    ordered = sorted(scores, key=lambda c: (-scores[c], c))
    return list(
        _diversify(
            (
                Hit(c, vacancy[c], scores[c], ranks[c].get("fulltext"), ranks[c].get("vector"))
                for c in ordered
            ),
            max_per_vacancy,
            top_k,
        )
    )


def _diversify(hits: Iterable[Hit], max_per_vacancy: int, top_k: int) -> Iterable[Hit]:
    per_vacancy: dict[str, int] = defaultdict(int)
    n = 0
    for hit in hits:
        if per_vacancy[hit.vacancy_id] >= max_per_vacancy:
            continue
        per_vacancy[hit.vacancy_id] += 1
        yield hit
        n += 1
        if n >= top_k:
            return


_EMPTY_FT = """
ft AS (SELECT NULL::text AS chunk_id, NULL::text AS vacancy_id, NULL::bigint AS rank,
              NULL::float8 AS score WHERE false)
"""

HYBRID_SQL = """
WITH {ft},
{vec},
fused AS (
    SELECT coalesce(ft.chunk_id, vec.chunk_id) AS chunk_id,
           coalesce(ft.vacancy_id, vec.vacancy_id) AS vacancy_id,
           coalesce(1.0::float8 / (%(k)s + ft.rank), 0)
             + coalesce(1.0::float8 / (%(k)s + vec.rank), 0) AS score,
           ft.rank AS ft_rank,
           vec.rank AS vec_rank
    FROM ft FULL OUTER JOIN vec ON vec.chunk_id = ft.chunk_id
),
diversified AS (
    SELECT *, row_number() OVER (PARTITION BY vacancy_id ORDER BY score DESC, chunk_id) AS nth
    FROM fused
)
SELECT chunk_id, vacancy_id, score, ft_rank, vec_rank
FROM diversified
WHERE nth <= %(max_per_vacancy)s
ORDER BY score DESC, chunk_id
LIMIT %(top_k)s
"""


def hybrid_search_sql(
    conn: psycopg.Connection[Any],
    query: str,
    query_vector: Vectors,
    model_id: str,
    *,
    k: int = 60,
    candidates: int = 50,
    max_per_vacancy: int = 2,
    top_k: int = 8,
    ef_search: int = 80,
    filters: Filters | None = None,
) -> list[Hit]:
    f = filters or Filters()
    where, params = f.sql()
    tsq = tsquery_text(query)
    ft = FULLTEXT_CTE.format(joins=f.joins(), filters=where) if tsq else _EMPTY_FT
    vec = VECTOR_CTE.format(joins=f.joins(), filters=where)
    set_search_params(conn, max(ef_search, candidates), bool(params))
    rows = conn.execute(
        HYBRID_SQL.format(ft=ft, vec=vec).encode(),
        {
            "tsq": tsq,
            "qvec": to_pgvector(query_vector),
            "model": model_id,
            "candidates": candidates,
            "k": k,
            "max_per_vacancy": max_per_vacancy,
            "top_k": top_k,
            **params,
        },
    ).fetchall()
    return [Hit(r[0], r[1], float(r[2]), r[3], r[4]) for r in rows]


def search(
    conn: psycopg.Connection[Any],
    query: str,
    query_vector: Vectors | None,
    model_id: str,
    *,
    mode: Mode = "hybrid",
    k: int = 60,
    candidates: int = 50,
    max_per_vacancy: int = 2,
    top_k: int = 8,
    ef_search: int = 80,
    filters: Filters | None = None,
    engine: Literal["sql", "python"] = "sql",
    tracer: Tracer | None = None,
) -> list[Hit]:
    """One entry point for the API, RAG and evaluation (fulltext-only / vector-only / hybrid).

    `tracer` adds one span per step (no-op when tracing is off).
    """
    tr = tracer or Tracer(None)
    params = {"candidates": candidates, "ef_search": ef_search, "k": k, "top_k": top_k}
    if mode == "hybrid" and engine == "sql":
        if query_vector is None:
            raise ValueError("hybrid search needs a query vector")
        with tr.span("retrieve_hybrid_sql", as_type="retriever", metadata=params) as sp:
            hits = hybrid_search_sql(
                conn,
                query,
                query_vector,
                model_id,
                k=k,
                candidates=candidates,
                max_per_vacancy=max_per_vacancy,
                top_k=top_k,
                ef_search=ef_search,
                filters=filters,
            )
            sp.update(output=_hit_summary(hits))
        return hits
    ranked: dict[str, Sequence[tuple[str, str, int]]] = {}
    if mode in ("hybrid", "fulltext"):
        with tr.span("retrieve_fulltext", as_type="retriever", metadata=params) as sp:
            ranked["fulltext"] = [
                (c, v, r)
                for c, v, r, _ in fulltext_search(
                    conn, query, candidates=candidates, filters=filters
                )
            ]
            sp.update(output={"candidates": len(ranked["fulltext"])})
    if mode in ("hybrid", "vector"):
        if query_vector is None:
            raise ValueError(f"{mode} search needs a query vector")
        with tr.span("retrieve_vector", as_type="retriever", metadata=params) as sp:
            ranked["vector"] = [
                (c, v, r)
                for c, v, r, _ in vector_search(
                    conn,
                    query_vector,
                    model_id,
                    candidates=candidates,
                    ef_search=ef_search,
                    filters=filters,
                )
            ]
            sp.update(output={"candidates": len(ranked["vector"])})
    with tr.span("rrf_fuse", metadata=params) as sp:
        hits = rrf_fuse(ranked, k=k, max_per_vacancy=max_per_vacancy, top_k=top_k)
        sp.update(output=_hit_summary(hits))
    return hits


def _hit_summary(hits: Sequence[Hit]) -> dict[str, Any]:
    return {
        "hits": len(hits),
        "vacancies": [h.vacancy_id for h in hits],
        "top_score": round(hits[0].score, 6) if hits else None,
    }
