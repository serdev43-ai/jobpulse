# Runbook

For whoever is on call for jobpulse (today: the owner, on a laptop). Every failure below has a
drill that reproduces it on the test database and proves the recovery: `make drill-<id>`
(`make drills` runs all and writes `evaluation/reports/drills_<date>.json`; the numbers quoted
here come from the 2026-12-20 run).

Where to look first:

| Signal | Where |
|---|---|
| Run failed | Dagster UI (http://localhost:3000) → Runs; Telegram alert from `alert_on_run_failure` (if `TELEGRAM_*` set) |
| Data quality | Dagster asset checks on `core/vacancies`, `core/extractions`, `core/chunks`, `core/embeddings`; `make dbt-test` |
| One request / call | `core.llm_calls` (every LLM / embedding call, `trace_id`, `run_id`); Langfuse trace if `LANGFUSE_*` set |
| Logs | JSON lines with `run_id`, `source`, `partition` — `docker compose logs dagster-daemon` |

---

## Failures

### a) A source returns 429 / 503 — `make drill-a`

- **Symptom:** `http_retry` warnings for one host; if it persists, the source's asset fails
  (`ResourceExtractionError` inside `PipelineStepFailed`).
- **Detection:** log lines `http_retry` (attempt, next sleep); run failure alert; `sources_nonempty`
  check fails for that day.
- **Impact:** that source misses the day; other sources load (one broken source does not block
  the rest; the CLI still exits non-zero).
- **What the code does:** exponential backoff with jitter (2, 4, 8 … s, `HTTP_MAX_ATTEMPTS`), and
  `Retry-After` blocks the host's rate-limit bucket. A failed extract loads nothing — no partial rows.
- **Fix:** nothing if transient. If it lasts: check the source's status page / ToS; lower
  `RATE_LIMIT_RPS`; if the terms changed, stop using the source (docs/sources.md).
- **Backfill:** rerun the day — `make materialize DAY=YYYY-MM-DD` (or the partition in Dagster).
  Merge on primary key keeps reruns duplicate-free.
- **Drill result:** DOU feed answered 503 → 429 → 200 and loaded; Himalayas failed after 3 calls
  with 0 rows; after two reruns 9 core rows, 9 distinct.

### b) Schema drift — a field changes type — `make drill-b`

- **Symptom:** load fails at `normalize` with `DataValidationError … contract_mode=freeze`.
- **Detection:** run failure alert; the log names table, column and offending item.
- **Impact:** that source stops loading; earlier data untouched (the bad type never reaches the
  table).
- **Fix:**
  1. Look at a real response (`HTTP_CACHE_DIR` in dev) and decide: coerce in the source mapping,
     or accept the new type (update `RAW_COLUMNS`, add a migration note to docs/data_contracts.md).
  2. **Drop the stale package first:** dlt keeps the failed load package and retries *it* on the
     next run, ignoring new data. `make ingest-abort-pending SOURCE=<source>`
     (in Docker: `docker compose run --rm dagster-daemon python -m jobpulse.ingestion.pipeline
     --source <source> --abort-pending`).
  3. Rerun the affected window: `python -m jobpulse.ingestion.pipeline --source <source> --since <day>`.
- **Drill result:** plain rerun after the fix failed again (pending package); after aborting
  1 package the rerun loaded and the row count was unchanged (1 → 1).

### c) Ollama down in the middle of extraction — `make drill-c`

- **Symptom:** `extraction` log lines with `status=failed`, error `connection refused`.
- **Detection:** `core.llm_calls.status = 'error'`; extraction asset logs `failed=N`.
- **Impact:** those vacancies have no extraction yet; marts show them with `has_extraction = false`.
- **Fix:** start Ollama (`ollama serve`), then rerun extraction (`make extract`, or re-materialize
  the partition). Done rows are cache hits; only failed rows are called again.
- **Drill result:** 9 vacancies, provider died after 4 → run 1: 4 ok / 5 failed; run 2: 4 cache
  hits, exactly 5 provider calls, 5 ok; run 3: 0 provider calls, 9 cache hits.

### d) LLM returns invalid JSON or an impossible salary — `make drill-d`

- **Symptom:** `status=invalid` rows; validation messages in `core.extractions.error`.
- **Detection:** asset check *validation failure rate < 10%* fails; `mart_extraction_quality`.
- **Impact:** invalid rows are excluded from marts; a hallucinated value never lands (pydantic
  validation + one repair turn with the error message, then `invalid`).
- **Fix:** inspect `core.extractions.error` and the Langfuse generations; fix the prompt or model
  (→ g), then `python -m jobpulse.extraction.extractor --retry-invalid`. Invalid rows are not
  retried silently on normal runs (that would burn tokens on the same mistake).
- **Drill result:** 3 of 9 vacancies invalid after repair (failure rate 0.333, check failed);
  normal rerun skipped 3; `--retry-invalid` with a fixed provider: 3 calls, 3 ok, check passed
  (0.0).

### e) Postgres restart during a load — not drilled

Optional in the brief, not done. Expected behaviour (untested here): the dlt load package stays
in the pipeline dir and is retried by the next run; if it is broken, use the step b.2 abort.

### f) Late-arriving data — `make drill-f`

- **Symptom:** none at runtime; a vacancy published days ago shows up in a feed only now.
- **What the code does:** the incremental cursor re-reads the last 3 days (`lag`), so items up to
  3 days late are caught by the normal run. Older ones need a backfill window, which is stateless
  and does not move the regular cursor.
- **Backfill a date range:**
  - Dagster (all assets downstream follow by automation): `make backfill START=2026-12-01 END=2026-12-07`
  - one source by hand: `python -m jobpulse.ingestion.pipeline --source himalayas --since 2026-12-01 --until 2026-12-08`
- **Drill result:** a 2-day-late item was caught by the regular run; a 5-day-late item was not,
  and the 6-day backfill window loaded it (raw rows 1 → 3, no duplicates).

### g) Prompt (or model) change — `make drill-g`

- **Symptom:** a new prompt file or `EXTRACT_PROMPT` / `LLM_MODEL` value.
- **Detection:** `prompt_version_sensor` sees the version differ from the latest stored rows and
  alerts (default) or launches `reextract_job` (`REEXTRACT_ON_PROMPT_CHANGE=true`); it fires
  once per change (cursor).
- **How to re-extract with a new prompt/model:**
  1. Add `src/jobpulse/extraction/prompts/extract_vN.md` (never edit an old file: the version is
     name + content hash, an edit would create a new version anyway).
  2. `make reextract PROMPT=extract_vN [MODEL=…]` — writes new rows next to the old ones.
  3. `make eval-extraction` — compare versions on the labelled set (docs/evaluation.md).
  4. Switch the marts: `DBT_CURRENT_PROMPT_VERSION=<version> DBT_CURRENT_MODEL_ID=<model> make dbt-build`
     and set `EXTRACT_PROMPT` for new data.
  5. Keep the old rows until the comparison is written down; then delete by version if needed.
- **Drill result:** sensor requested `reextract-rules_v2` once; after re-extraction 9 rows for
  `rules_v1` and 9 for `rules_v2`; a rerun was 9 cache hits. On real data: docs/evaluation.md
  ("Prompt change v1 → v2").

### h) Embedding model change, blue/green — `make drill-h`

- **Why not just `make embed` with a new `EMBED_MODEL`:** that re-embeds in place batch by batch,
  so for minutes the live index mixes two models.
- **How to rebuild / switch the vector index:**
  1. `make embed-switch ACTION=prepare MODEL=multilingual-e5-large` — vectors for every chunk go
     to `core.embedding_cache` only; live search untouched; resumable.
  2. `make embed-benchmark`, `make eval-retrieval` — decide.
  3. `make embed-switch ACTION=switch MODEL_ID='<full id>'` — one transaction; refuses if any
     chunk lacks a vector.
  4. Set `EMBED_MODEL`, restart API/Dagster. Between 3 and 4 vector search returns nothing for
     the old id and answers fall back to full text — keep that gap short.
  5. Rollback = switch back (old vectors are still cached). After a while:
     `make embed-switch ACTION=retire MODEL_ID='<old id>'` (refuses while it is live).
- **Rebuild from scratch** (same model, e.g. after `CHUNKER_VERSION` changes): `make embed` —
  chunks are re-synced and vectors come from the cache where the text did not change.
- **Drill result:** 11 chunks; switch refused before prepare; after prepare live index still
  100% blue; switch moved 11 rows at once; retire of the live model refused; rollback 11 rows.

---

## Routine operations

### Retention — `make drill-retention`

Weekly Dagster schedule `retention_schedule` (Sunday 03:40 Kyiv) materializes `core/retention`:
raw descriptions older than 90 days → NULL, vacancies unseen for 180 days → archived (excluded from
search, RAG and the API, kept for historical marts). By hand: `make retention` (`DRY=1` first).
Drill result: dry run and real run both 3 purged / 3 archived, rerun 0 / 0, live vacancies 9 → 6.

### Rotate keys

Keys live only in `.env` (local) or the CI secret store; never in git (gitleaks / detect-secrets
in pre-commit).

| Key | Rotate at | Then |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio | update `.env`, `docker compose up -d` (containers read `.env`) |
| `LANGFUSE_PUBLIC_KEY` / `SECRET_KEY` | Langfuse project → Settings → API keys (self-hosted: new values in `.env.obs`, `make obs-down obs-up`) | update `.env`, restart; old traces stay |
| `TELEGRAM_BOT_TOKEN` | @BotFather `/revoke` | update `.env`, restart the daemon |
| Postgres password | `ALTER ROLE jobpulse PASSWORD …` | update `POSTGRES_PASSWORD` / `DATABASE_URL`, `make down up` |

After rotating, check one call works (`make ask Q="test"` with tracing on shows a new trace).

### Data removal request

Someone asks to remove a vacancy or their data:

1. Find it: `SELECT vacancy_id, source, source_url FROM core.vacancies WHERE source_url = '<url>'`
   (or by title/company).
2. Delete from core — extractions, their skills and chunks cascade from `core.vacancies`:
   `DELETE FROM core.vacancies WHERE vacancy_id = '<id>'; DELETE FROM core.llm_calls WHERE vacancy_id = '<id>';`
   then drop vectors whose text is gone:
   `DELETE FROM core.embedding_cache e WHERE NOT EXISTS (SELECT 1 FROM core.chunks c WHERE c.chunk_hash = e.chunk_hash);`
3. Delete the raw row: `DELETE FROM raw_<source>.jobs WHERE source_item_id = '<item>'` and the
   dev HTTP cache (`data/http_cache`) if it holds the page.
4. Rebuild marts (`make dbt-build`) and, if it was in the public demo fixture, rebuild and
   republish it (`make rag-fixture`).
5. Langfuse: delete traces with that `vacancy_id` in metadata (UI → Traces → filter → delete).
6. Note the request (date, what was removed) in the owner's records — not in the repo.

Personal data (emails, phones, handles, names) is redacted before core, so a person's request is
usually satisfied by step 3 (raw text) plus the retention job.

### Health checks after any recovery

```bash
make dbt-test           # marts and PII tests
make test-int           # includes the asset-check functions on the test DB
make eval               # retrieval gate (fixture) + dev numbers
```
