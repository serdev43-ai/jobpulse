# 0002 — Postgres + pgvector as the single store

- Status: accepted
- Date: 2026-12-18

## Context
We need relational storage for raw/core/analytics layers (dbt), full-text search for exact tool names ("dbt", "ADF"), and a vector index for multilingual semantic search. Expected volume: thousands to low tens of thousands of vacancies, ~10 chunks each → < 500k vectors of 1024 dims. Budget is $0 and the stack must run on a laptop.

## Decision
One Postgres 16 database (image `pgvector/pgvector:pg16`) with extensions `vector` (HNSW indexes), `pg_trgm` (fuzzy dedup) and `unaccent` (accent-insensitive FTS). Schemas: `raw_*` (dlt), `core`, `analytics` (dbt), `dagster` (orchestrator storage).

## Consequences
- Hybrid search (FTS + vector + RRF) is one SQL query with joins to metadata filters — no cross-system consistency problems.
- Backups, migrations, access control and local setup are one system.
- dbt, Dagster, the API and the MCP server share one connection string.
- pgvector HNSW memory grows with vector count; at ~10M+ vectors we would need partitioning or a dedicated vector store (see `docs/scaling_100x.md`).
- No Ukrainian stemmer in Postgres FTS; we use the `simple` config + `unaccent`, and vectors carry multilingual recall.

## Alternatives
- **Qdrant / Weaviate** next to Postgres: better ANN features and filtering at scale, but a second system to run, sync and back up; vectors and metadata could drift apart.
- **BigQuery / Snowflake** as warehouse: realistic for analytics but needs a cloud account and either card or free-tier quotas; no local dev; vector search there is a separate feature.
- **DuckDB**: excellent for analytics, but weak for concurrent serving (API + Dagster + dbt writing at once) and vector search via extension is less mature.

Revisit at 100x volume.
