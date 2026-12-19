# 0006 — Orchestration with Dagster: daily partitions, single-run backfills, eager downstream

- Status: accepted
- Date: 2026-12-19
- Versions: dagster 1.13.35, dagster-dlt / dagster-dbt / dagster-postgres 0.29.35

## Context
The pipeline (dlt sources → core → extraction → dbt marts) needs schedules, backfills, lineage, data-quality gates, retries and alerts. It runs on a laptop (Docker Desktop) for $0. RSS feeds and the job APIs only serve *recent* postings, and we promised DOU/Djinni at most one request per feed category per day (docs/sources.md).

## Decisions
1. **Software-defined assets.** Ingestion uses `@dlt_assets` (one multi-asset per source, key `raw_<source>_jobs`, pool `source_<source>`); dbt uses `@dbt_assets` from the manifest, with dbt sources mapped onto the Python assets that write them, so the lineage graph runs from each feed to every mart. dbt tests appear as asset checks.
2. **Daily partitions on `published_at` (UTC), start = first real data day (2026-11-19)** for ingestion, `core_vacancies` and extraction. A partition is a time window passed to the existing stateless backfill path (dlt `initial_value`/`end_value`, `build_core(since, until)`, `run_extraction(since, until)`), so any partition can be re-run: dlt merges on `source_item_id`, core upserts on `vacancy_id`, extraction is cached by content hash. The integration test reruns a range and compares row counts.
3. **`BackfillPolicy.single_run()` on every partitioned asset.** A 7-day backfill is one run with one 7-day window, so each feed is fetched once, not seven times. A per-partition backfill would multiply requests to the sources and break the politeness rule above. Backfills only find what the feeds still list; there is no history to recover beyond that.
4. **Marts are unpartitioned** and rebuilt in about 1 s (ADR 0005); they depend on all partitions anyway (weekly shares, 4-week windows).
5. **One schedule, eager downstream.** Only ingestion is scheduled (06:17 Europe/Kyiv, which is after the UTC day has closed, for yesterday's UTC partition). Extraction and dbt use `AutomationCondition.eager()`: they update when an upstream partition changes, whether the trigger was the schedule, a backfill or a manual run. This avoids a second schedule that could race the first, and avoids sensors that duplicate what the automation daemon already does. Our own automation sensor ships running (Dagster's default one ships stopped). For the unpartitioned dbt models the "no missing upstream partition" clause of `eager()` is dropped: early days that the feeds no longer list will never be materialized, and plain `eager()` would block the marts forever (observed on the first Docker run).
6. **Checks live inside the partitioned assets** (`check_specs` + `AssetCheckResult`), because only there is the partition window known. Blocking (ERROR) checks:
   - no duplicate IDs;
   - no PII (the redactor is re-run on stored text);
   - at least one source has rows;
   - extraction validation-failure rate < 10%;
   - versions are present.

   Warn-only checks:
   - daily volume within 3σ of the trailing 14 days (skipped with a note while history is shorter than 7 days);
   - unmapped-skill rate < 15%.

   Freshness: `FreshnessPolicy.time_window(fail 36 h, warn 26 h)` on `core_vacancies`, which is the API that 1.13 recommends.
7. **Retries:** `RetryPolicy(3, delay 30 s, exponential, ± jitter)` on extraction and in the ingestion job (`op_retry_policy`). Inside a step, HTTP calls already retry with tenacity and honour `Retry-After`. Runs are not retried blindly.
8. **Concurrency:**
   - Pools allow at most one step per source and one LLM step at a time.
   - Run tags allow one ingestion run and one re-extraction at a time.
   - Executor `max_concurrent: 2`. The first Docker run started five parallel step processes, each importing dagster, dbt and dlt, on a Docker VM (8 GB) shared with another project's Airflow stack. Postgres dropped connections ("server terminated abnormally") and the Docker VM stopped responding until it restarted. The logs do not prove an out-of-memory kill, but bounding parallel steps removes the most likely cause.
9. **Sensors:**
   - Prompt-version change: by default it only alerts (log + optional Telegram). With `REEXTRACT_ON_PROMPT_CHANGE=true` it launches `reextract_job`.
   - Unmapped skills ≥ `TAXONOMY_REVIEW_THRESHOLD`: launches a short report run tagged `needs-taxonomy-review`.
   - `run_failure_sensor`: writes a log line and sends an optional Telegram message (free Bot API, no-op without a token).
10. **Run monitoring** is on: a run whose worker died (the Docker VM restarted once mid-run) is marked failed after a timeout, so it alerts instead of showing "Started" forever.
11. **Deployment:** one image is used for the webserver, the daemon and runs. Run, event and schedule storage live in the `dagster` schema of the same Postgres (`search_path` via connection params), so there is one database to back up. A one-shot `migrate` service applies core migrations before Dagster starts.

## Consequences
- `make up` starts Postgres and Dagster (UI :3000). `make materialize DAY=…` and `make backfill START=… END=…` run in the container through the CLI (`dagster asset materialize --partition / --partition-range`). The daily schedule ships **stopped**: turning it on in the UI is an explicit choice to start polling the sources every day.
- The automation-condition sensor must be running for eager downstream updates. Without it, run `make materialize`, which also builds the marts.

## Alternatives
- Plain `@asset` wrappers around `run_source` (no dagster-dlt): simpler, but would lose the per-resource dlt metadata and the standard integration. Kept as the CLI path (`make ingest`).
- Per-partition backfills: rejected, because they multiply requests to the sources (decision 3).
- Airflow: heavier to run locally, task-centric rather than asset-centric, and has no built-in asset checks or lineage of dbt models.
