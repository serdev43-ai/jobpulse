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

## Phase 3 — LLM extraction
- Reproducibility = temperature 0 + seed + versioned prompts whose version is a hash of the file; the version is part of the cache key and stored on every row, so a silent prompt edit can never mix outputs.
- The cache key is the *text* version (content_hash), not the vacancy: duplicates with identical text are extracted once.
- Append-only results: a new prompt/model writes new rows and dbt picks the "current" version through vars, so rollback is a config change.
- Validation is part of the loop: Pydantic errors are fed back as a repair turn; invalid after N attempts is a data-quality signal (asset check), not an exception.
- A boring keyword baseline is worth having: the pipeline runs without an LLM, and the LLM has to prove it is better on hand-labelled data.
- Bug found: on a repair turn the rules "provider" parsed the error message instead of the vacancy — always take the vacancy from the first user message.
- Accuracy needs human labels. The CLI pre-fills suggestions but every item needs an explicit confirmation; labels never contain vacancy text (public repo).
- Schema limits are data contracts too: real vacancies listed 46 skills, more than the 40 we allowed; the rows were marked invalid (not silently truncated), we raised the limit to 60 and retried only those rows.

## Phase 4 — dbt marts
- Contracts + grain tests on every mart turn "the dashboard looks off" into a failing build with a row-level reason.
- The first real-data look found two bugs no unit test would: one role posted in 5 countries counted 5 times (and in 5 currencies), and a currency missing from the FX seed silently became NULL salary. Look at the rows before trusting the aggregates.
- Growth as share change (pp) with a minimum sample, not raw counts: adding a source must not look like market growth.
- Tables instead of incremental models at this size: simpler, and a prompt/model switch rewrites everything anyway.
- Dropping a package (dbt_utils) for two 5-line tests made the build fully offline for CI.
