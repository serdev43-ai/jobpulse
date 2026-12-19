"""Chunk and embedding assets (Phase 6).

Both are unpartitioned: the index mirrors *all* canonical vacancies (re-posts, archiving and
dedup decisions in any partition change which chunks must exist), and both steps are
incremental anyway — unchanged chunks keep their embedding, embeddings are cached by
(chunk_hash, embed_model_id). They run after core_vacancies and fct_vacancy (the card chunk
carries current seniority / skills / salary).
"""

import dagster as dg

from jobpulse.embeddings.chunking import CHUNKER_VERSION
from jobpulse.embeddings.embedder import build_embedder
from jobpulse.embeddings.index import build_index
from jobpulse.orchestration import checks
from jobpulse.orchestration.assets import CORE, ERROR, WARN, _result
from jobpulse.orchestration.resources import PostgresResource

CHUNKS = dg.AssetKey("vacancy_chunks")
EMBEDDINGS = dg.AssetKey("vacancy_embeddings")
FCT_VACANCY = dg.AssetKey("fct_vacancy")

# Runs when core or the fact table changed; ignores upstream partitions that never ran.
INDEX_CONDITION = (
    dg.AutomationCondition.eager()
    .without(~dg.AutomationCondition.any_deps_missing())
    .with_label("eager_ignoring_missing_partitions")
)


@dg.asset(
    key=CHUNKS,
    deps=[CORE, FCT_VACANCY],
    group_name="retrieval",
    kinds={"python", "postgres"},
    description=f"Section-aware chunks + one card chunk per vacancy (core.chunks, {CHUNKER_VERSION}).",
    automation_condition=INDEX_CONDITION,
    check_specs=[
        dg.AssetCheckSpec("every_vacancy_chunked", asset=CHUNKS, blocking=True),
        dg.AssetCheckSpec("no_pii_in_chunks", asset=CHUNKS, blocking=True),
    ],
)
def vacancy_chunks(postgres: PostgresResource) -> dg.MaterializeResult:  # type: ignore[type-arg]
    stats = build_index(postgres.settings(), database_url=postgres.database_url, chunk_only=True)
    with postgres.connect() as conn:
        results = [
            _result(
                "every_vacancy_chunked", checks.chunk_coverage(conn, CHUNKER_VERSION), ERROR, CHUNKS
            ),
            _result("no_pii_in_chunks", checks.chunk_pii(conn), ERROR, CHUNKS),
        ]
    return dg.MaterializeResult(
        metadata={
            "chunker_version": CHUNKER_VERSION,
            "vacancies": stats.vacancies,
            "chunks": stats.chunks,
            "changed": stats.changed,
            "deleted": stats.deleted,
        },
        check_results=results,
    )


@dg.asset(
    key=EMBEDDINGS,
    deps=[CHUNKS],
    group_name="retrieval",
    kinds={"python", "pgvector"},
    description="bge-m3 vectors in core.chunks.embedding (HNSW, cosine), cached per chunk hash.",
    automation_condition=INDEX_CONDITION,
    pool="embed",
    check_specs=[
        dg.AssetCheckSpec("all_chunks_embedded", asset=EMBEDDINGS, blocking=True),
        dg.AssetCheckSpec("unit_norm_vectors", asset=EMBEDDINGS),
    ],
)
def vacancy_embeddings(postgres: PostgresResource) -> dg.MaterializeResult:  # type: ignore[type-arg]
    settings = postgres.settings()
    embedder = build_embedder(
        settings.embed_provider,
        settings.embed_model,
        settings.embed_cache_dir,
        settings.embed_batch_size,
    )
    stats = build_index(settings, embedder=embedder, database_url=postgres.database_url)
    with postgres.connect() as conn:
        results = [
            _result(
                "all_chunks_embedded",
                checks.embedding_coverage(conn, embedder.model_id),
                ERROR,
                EMBEDDINGS,
            ),
            _result("unit_norm_vectors", checks.embedding_norms(conn), WARN, EMBEDDINGS),
        ]
    return dg.MaterializeResult(
        metadata={
            "embed_model_id": embedder.model_id,
            "embedded": stats.embedded,
            "cache_hits": stats.cache_hits,
            "chunks": stats.chunks,
        },
        check_results=results,
    )
