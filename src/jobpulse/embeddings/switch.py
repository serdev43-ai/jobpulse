"""Blue/green switch of the embedding model.

Live search reads `core.chunks.embedding`, one model at a time (queries filter on
`embed_model_id`). Changing EMBED_MODEL and running `make embed` would re-embed in place and
commit per batch, so for minutes the index would mix two models and vector search would see
half the corpus. Blue/green avoids that:

1. **prepare** (green): embed every current chunk with the new model into `core.embedding_cache`
   only. The live index is untouched; the step is resumable (the cache is the checkpoint).
2. **evaluate**: `make embed-benchmark` / `make eval-retrieval` read the same cache.
3. **switch**: one transaction copies the new vectors into `core.chunks` and refuses if any chunk
   lacks one. Readers see the old model or the new one, never a mix.
4. Set `EMBED_MODEL` to the new model and restart readers. Until then queries are embedded with
   the old model, find no vectors with the old id and fall back to full text only (a degraded but
   correct answer; keep the gap short).
5. **rollback** = `switch` back to the old id: its vectors are still in the cache.
6. **retire** the old model's cache rows once the new one has run long enough.

    python -m jobpulse.embeddings.switch status
    python -m jobpulse.embeddings.switch prepare --model multilingual-e5-large
    python -m jobpulse.embeddings.switch switch --model-id 'intfloat/multilingual-e5-large@…'
    python -m jobpulse.embeddings.switch retire --model-id 'BAAI/bge-m3@…'
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import psycopg

from jobpulse.config import get_settings
from jobpulse.embeddings.embedder import EMBED_DIM, Embedder, build_embedder
from jobpulse.embeddings.index import to_pgvector
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)


class SwitchError(RuntimeError):
    """The switch would leave the live index incomplete or remove what is live."""


@dataclass(frozen=True)
class Coverage:
    model_id: str
    chunks: int
    cached: int
    live: int

    @property
    def complete(self) -> bool:
        return self.chunks > 0 and self.cached == self.chunks


def coverage(conn: psycopg.Connection[Any], model_id: str) -> Coverage:
    """How many current chunks have a cached vector for `model_id`, and how many are live."""
    row = conn.execute(
        """SELECT count(*),
                  count(*) FILTER (WHERE EXISTS (
                      SELECT 1 FROM core.embedding_cache e
                      WHERE e.chunk_hash = c.chunk_hash AND e.embed_model_id = %(m)s)),
                  count(*) FILTER (WHERE c.embed_model_id = %(m)s)
           FROM core.chunks c""",
        {"m": model_id},
    ).fetchone() or (0, 0, 0)
    return Coverage(model_id, int(row[0]), int(row[1]), int(row[2]))


def live_models(conn: psycopg.Connection[Any]) -> dict[str, int]:
    rows = conn.execute(
        "SELECT coalesce(embed_model_id, '<none>'), count(*) FROM core.chunks GROUP BY 1"
    ).fetchall()
    return {str(m): int(n) for m, n in rows}


def prepare(conn: psycopg.Connection[Any], embedder: Embedder, batch_size: int = 64) -> int:
    """Embed every chunk missing from the cache for this model. Live index untouched."""
    todo = conn.execute(
        """SELECT DISTINCT ON (c.chunk_hash) c.chunk_hash, c.title_line, c.text
           FROM core.chunks c
           WHERE NOT EXISTS (SELECT 1 FROM core.embedding_cache e
                             WHERE e.chunk_hash = c.chunk_hash AND e.embed_model_id = %s)
           ORDER BY c.chunk_hash""",
        (embedder.model_id,),
    ).fetchall()
    done = 0
    for i in range(0, len(todo), batch_size):
        batch = todo[i : i + batch_size]
        started = time.perf_counter()
        vectors = embedder.embed([f"{t}\n{x}" for _, t, x in batch])
        if vectors.shape[1] != EMBED_DIM or not np.all(np.isfinite(vectors)):
            raise SwitchError(f"bad embeddings from {embedder.model_id}: shape {vectors.shape}")
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO core.embedding_cache (chunk_hash, embed_model_id, embedding)
                   VALUES (%s, %s, %s::vector) ON CONFLICT DO NOTHING""",
                [
                    (h, embedder.model_id, to_pgvector(v))
                    for (h, _, _), v in zip(batch, vectors, strict=True)
                ],
            )
        conn.commit()
        done += len(batch)
        log.info(
            "green_batch",
            model_id=embedder.model_id,
            done=done,
            total=len(todo),
            seconds=round(time.perf_counter() - started, 2),
        )
    return done


def switch(conn: psycopg.Connection[Any], model_id: str) -> int:
    """Make `model_id` live in one transaction; refuse unless every chunk has its vector."""
    with conn.transaction():
        # Block concurrent chunk syncs so coverage cannot change between the check and the copy.
        conn.execute("LOCK TABLE core.chunks IN SHARE ROW EXCLUSIVE MODE")
        cov = coverage(conn, model_id)
        if not cov.complete:
            raise SwitchError(
                f"{model_id}: {cov.cached}/{cov.chunks} chunks have vectors; run prepare first"
            )
        updated = conn.execute(
            """UPDATE core.chunks c SET embedding = e.embedding, embed_model_id = e.embed_model_id,
                      embedded_at = now()
               FROM core.embedding_cache e
               WHERE e.chunk_hash = c.chunk_hash AND e.embed_model_id = %s
                 AND c.embed_model_id IS DISTINCT FROM %s""",
            (model_id, model_id),
        ).rowcount
    log.info("embedding_model_switched", model_id=model_id, updated=updated)
    return updated


def retire(conn: psycopg.Connection[Any], model_id: str) -> int:
    """Delete a model's cached vectors; refuses while any live chunk still uses it."""
    if live_models(conn).get(model_id):
        raise SwitchError(f"{model_id} is live; switch to another model before retiring it")
    deleted = conn.execute(
        "DELETE FROM core.embedding_cache WHERE embed_model_id = %s", (model_id,)
    ).rowcount
    conn.commit()
    log.info("embedding_model_retired", model_id=model_id, deleted=deleted)
    return deleted


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Blue/green embedding model switch")
    parser.add_argument("action", choices=["status", "prepare", "switch", "retire"])
    parser.add_argument("--model", help="model name for prepare (as EMBED_MODEL)")
    parser.add_argument("--model-id", help="full embed_model_id for switch/retire/status")
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    with psycopg.connect(s.database_url) as conn:
        if args.action == "prepare":
            emb = build_embedder(
                s.embed_provider, args.model or s.embed_model, s.embed_cache_dir, s.embed_batch_size
            )
            prepare(conn, emb, batch_size=max(s.embed_batch_size * 4, 16))
            print(json.dumps(asdict(coverage(conn, emb.model_id))))
        elif args.action == "switch":
            if not args.model_id:
                parser.error("switch needs --model-id")
            switch(conn, args.model_id)
        elif args.action == "retire":
            if not args.model_id:
                parser.error("retire needs --model-id")
            retire(conn, args.model_id)
        out: dict[str, Any] = {"live": live_models(conn)}
        if args.model_id:
            out["coverage"] = asdict(coverage(conn, args.model_id))
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
