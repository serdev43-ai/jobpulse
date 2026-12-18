# Learning log

## Phase 1 — scaffolding
- One Postgres with pgvector covers relational, full-text and vector search at this scale (ADR 0002); fewer moving parts beats "best tool per job" for a laptop stack.
- Config only from env (pydantic-settings): the same code runs locally, in Compose and in CI. `env_ignore_empty` matters: `.env.example` ships empty keys and an empty string is not "unset".
- structlog loggers created at import time must stay lazy (pass initial values to `get_logger`, don't `.bind()` at import), otherwise they freeze the default config before `configure_logging` runs.
- CI service containers can't mount init scripts, so CI applies `docker/postgres/init/*.sql` explicitly — keep that the single source of DB bootstrap.

## Phase 2 — ingestion
- Read robots.txt and terms before writing a loader: Remotive's docs invite API use but its robots.txt disallows `/api/*`, so we dropped it; DOU's rules forbid automated collection without consent, so we read only its RSS, like a feed reader, and record the risk.
- dlt gives three things for free: incremental state stored in the destination, merge on primary key, and schema contracts. `data_type: freeze` turns upstream type drift into a loud failure (tested).
- Incremental cursors miss late-arriving items unless you re-read a window (`lag`); merge on the key makes the overlap idempotent.
- dlt creates `<dataset>_staging` schemas for merges — anything that discovers raw tables must exclude them (we initially loaded every row twice into core).
- Feed categories are not a relevance filter: Djinni's "Data Engineer" feed contained Optical and System engineers. Filter on titles and log drop counts per reason.
- Redact PII before the clean layer, not at serving time, so the LLM, traces and embeddings never see it.
- IDs as hashes of natural keys make every rerun idempotent and give the LLM cache a key for free (`content_hash`).
