"""Write docs/sql/explain_vector.md: EXPLAIN ANALYZE of the vector query on the dev DB.

uv run python scripts/explain_vector.py
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from jobpulse.config import get_settings
from jobpulse.embeddings.embedder import build_embedder
from jobpulse.embeddings.index import to_pgvector
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.vector import VECTOR_CTE

OUT = Path("docs/sql/explain_vector.md")
QUERY = "junior data engineer remote EU"


def plan(conn: psycopg.Connection[tuple[str]], filters: Filters, params: dict[str, object]) -> str:
    where, fparams = filters.sql()
    sql = "EXPLAIN (ANALYZE, COSTS OFF) WITH " + VECTOR_CTE.format(
        joins=filters.joins(), filters=where
    )
    sql += " SELECT * FROM vec ORDER BY rank"
    rows = conn.execute(sql.encode(), {**params, **fparams}).fetchall()
    text = "\n".join(r[0] for r in rows)
    return re.sub(r"'\[[-0-9.e,]{100,}\]'", "'[…1024 floats…]'", text)


def main() -> None:
    s = get_settings()
    emb = build_embedder(s.embed_provider, s.embed_model, s.embed_cache_dir)
    params = {"qvec": to_pgvector(emb.embed([QUERY])[0]), "model": emb.model_id, "candidates": 50}
    with psycopg.connect(s.database_url) as conn:
        n = conn.execute("SELECT count(*) FROM core.chunks WHERE embedding IS NOT NULL").fetchone()
        conn.execute(f"SET LOCAL hnsw.ef_search = {s.hnsw_ef_search}".encode())
        natural = plan(conn, Filters(), params)
        conn.execute(b"SET LOCAL enable_seqscan = off")
        forced = plan(conn, Filters(), params)
        conn.rollback()
        conn.execute(f"SET LOCAL hnsw.ef_search = {s.hnsw_ef_search}".encode())
        conn.execute(b"SET LOCAL hnsw.iterative_scan = relaxed_order")
        filtered = plan(conn, Filters(region="EU_REMOTE"), params)
    OUT.write_text(
        f"""# EXPLAIN ANALYZE — vector query

Generated {datetime.now(UTC).date()} by `scripts/explain_vector.py` on the dev database:
{n[0] if n else "?"} embedded chunks, query "{QUERY}", `hnsw.ef_search = {s.hnsw_ef_search}`, top 50.

**Reading it.** At a few hundred rows the planner correctly prefers an exact sequential scan +
top-N sort over the HNSW index: reading every vector is cheaper than walking the graph, and the
result is exact. The index takes over as the table grows (or when sequential scans are priced
out, second plan). Our query shape — `ORDER BY embedding <=> $1 LIMIT n` directly on
`core.chunks`, joins only when a filter needs them — is the shape the index can serve.

## 1. Unfiltered, planner's choice

```text
{natural}
```

## 2. Unfiltered, `enable_seqscan = off` — the HNSW plan

```text
{forced}
```

## 3. Filter `region = EU_REMOTE`, `hnsw.iterative_scan = relaxed_order`

```text
{filtered}
```
""",
        encoding="utf-8",
    )
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
