"""Vector candidates: cosine distance (<=>) on the HNSW index.

`hnsw.ef_search` (default 40) bounds how many candidates the graph walk keeps; it must be ≥ the
LIMIT or results are silently truncated, so it is set per transaction. With filters, pgvector
≥ 0.8 `iterative_scan` keeps walking the graph until enough rows pass the filter, instead of
filtering a fixed top-ef list down to (possibly) nothing.
"""

from __future__ import annotations

from typing import Any

import psycopg

from jobpulse.embeddings.embedder import Vectors
from jobpulse.embeddings.index import to_pgvector
from jobpulse.retrieval.filters import Filters

VECTOR_CTE = """
vec AS (
    SELECT c.chunk_id, c.vacancy_id,
           row_number() OVER (ORDER BY c.embedding <=> %(qvec)s::vector, c.chunk_id) AS rank,
           1 - (c.embedding <=> %(qvec)s::vector) AS score
    FROM (
        SELECT c.chunk_id, c.vacancy_id, c.embedding
        FROM core.chunks c
        {joins}
        WHERE c.embed_model_id = %(model)s {filters}
        ORDER BY c.embedding <=> %(qvec)s::vector
        LIMIT %(candidates)s
    ) c
)
"""


def set_search_params(conn: psycopg.Connection[Any], ef_search: int, filtered: bool) -> None:
    conn.execute(f"SET LOCAL hnsw.ef_search = {int(ef_search)}".encode())
    if filtered:
        conn.execute(b"SET LOCAL hnsw.iterative_scan = relaxed_order")


def vector_search(
    conn: psycopg.Connection[Any],
    query_vector: Vectors,
    model_id: str,
    *,
    candidates: int = 50,
    ef_search: int = 80,
    filters: Filters | None = None,
) -> list[tuple[str, str, int, float]]:
    """[(chunk_id, vacancy_id, rank, cosine similarity)] best first."""
    f = filters or Filters()
    where, params = f.sql()
    set_search_params(conn, max(ef_search, candidates), bool(params))
    sql = (
        "WITH "  # noqa: S608 (fixed SQL fragments; values are bound params)
        + VECTOR_CTE.format(joins=f.joins(), filters=where)
        + " SELECT * FROM vec ORDER BY rank"
    )
    rows = conn.execute(
        sql.encode(),
        {"qvec": to_pgvector(query_vector), "model": model_id, "candidates": candidates, **params},
    ).fetchall()
    return [(r[0], r[1], int(r[2]), float(r[3])) for r in rows]
