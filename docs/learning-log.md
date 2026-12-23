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

## Phase 5 — Dagster orchestration
- Partitions are only useful if a partition can be re-run: every asset takes a time window and writes with merge/upsert/content-hash cache, so "rerun yesterday" is safe by construction.
- Backfill policy matters for politeness: one run per partition would fetch a feed N times; `BackfillPolicy.single_run()` makes a 7-day backfill one window and one request per feed.
- Checks belong where the window is known: blocking checks inside the partitioned asset stop extraction and marts from running on a bad day.
- dagster-dbt needs unique asset keys per dbt source, so the extraction step became a multi-asset that names every table it writes — the lineage graph became more honest as a side effect.
- `from __future__ import annotations` breaks Dagster's runtime check of the `context` type hint; orchestration modules do without it.
- Resource limits are part of the design: five parallel step processes (each importing dagster + dbt + dlt) on a shared laptop Docker VM coincided with Postgres dropping connections and the VM hanging (no OOM line in the logs, so the cause is likely, not proven). Executor `max_concurrent: 2` and per-source pools fixed the shape of the load.
- A VM crash left every HTTP cache file at 0 bytes: JSON sources failed loudly, but the RSS parser happily returned "zero jobs". Now cache writes are atomic (temp file + fsync + rename), empty cache files count as misses, and an empty or non-RSS body raises instead of parsing to nothing. Dagster runs also use a throw-away dlt working dir, since dlt keeps its real state in Postgres.
- `eager()` on a model that reads all partitions waits for *every* upstream partition to exist; with feeds that only list recent days that is never, so the marts use eager without the missing-deps clause.

## Phase 6 — Embeddings, hybrid search, RAG
- The ONNX export of bge-m3 gives the same vectors as the PyTorch model with a ~20 MB runtime; check the export's outputs (CLS pooling, normalisation, batch invariance) before trusting it.
- `unaccent()` is STABLE, so a generated tsvector column needs an IMMUTABLE wrapper that pins the dictionary.
- `websearch_to_tsquery` ANDs every word — useless for questions; OR the terms and let `ts_rank_cd` reward coverage.
- At a few hundred rows Postgres rightly ignores the HNSW index (an exact scan is cheaper). Keep the query in the shape the index can serve and verify the plan with seqscan priced out.
- RRF needs no score calibration; implementing it twice (SQL and Python) and asserting equality caught tie-ordering and NULL-rank details early.
- Retrieval cannot count. Aggregate questions get a statistics block from the marts with its own citation, and small samples are said out loud.
- Without verified labels, metrics are a regression baseline, not a quality claim — and keyword-rule labels favour full text; the per-language table showed exactly that.
- (Follow-up) A second embedding model (multilingual-e5-large) on 20 meaning-level queries: bge-m3 kept (recall@10 0.534 vs 0.444), and on these paraphrases hybrid trails vector-only — RRF lets weak full-text hits take top-10 slots. Which fusion is best depends on the query mix.

## Phase 7 — Observability, drills, runbook
- The Langfuse SDK is OpenTelemetry underneath, so it accepts an in-memory span exporter: real tracing code can be tested with no server. It also keeps one client per public key — tests need a fresh key per exporter.
- Tracing sits behind a small facade that is a no-op without keys and redacts + truncates everything leaving the process; `core.llm_calls` stays the source of truth and carries the `trace_id`.
- Drills found two real gaps: dlt keeps a package that failed on a contract violation and retries *it* next run, ignoring new data (fix: abort pending packages, now a make target); and the HTTP backoff base was hard-coded, which made the drill slow — now a setting.
- Blue/green for embeddings fits in the existing cache table: prepare into `embedding_cache`, switch in one transaction that refuses partial coverage, roll back by switching again.
- A prompt bump measured on the labels that motivated it is optimistic by construction; the v2 rules gained on salary and domain, and one plausible rule (city-only location → onsite) made things worse and was dropped.
- Self-hosting Langfuse v4 is six services (~3 GB RAM limits); on a shared laptop Docker VM it was not started — budget memory before adding observability infrastructure.

## Phase 8 — API, MCP, UI
- One query module behind REST, MCP and the static demo export kept three front ends consistent; the tests for each are thin because the queries are tested once.
- FastAPI resolves `Annotated` dependency aliases at import; defining them inside the app factory broke parameter resolution, so they live at module level.
- SSE over `fetch` (not `EventSource`) lets the UI POST a question and still stream; the tokenizer for the stream must round-trip whitespace exactly.
- A read-only database role for the API turned "the API cannot write" from a promise into a grant; only `core.llm_calls` accepts inserts.
- MCP tools need hard caps (20 results) and plain-text instructions; the model reads the tool descriptions as documentation.
- A real bug surfaced only in the UI: DOU titles arrived double-escaped (`&amp;amp;`). Decoding until stable fixed titles, companies and dedup keys.
- Error messages are part of the UI: "Failed to fetch" became "Cannot reach the API at … is `make api` running and is this origin allowed?".

## Phase 9 — Deploy, docs, demo
- A fresh clone must work without network or keys: `make demo` loads a committed 60-vacancy fixture with precomputed vectors.
- The public copy is defined by code, not by care: `demo-publish` cuts text to 300 characters and refuses a target equal to the source.
- Terraform providers need credentials even to plan, so CI validates always and plans only when the secrets exist.
- Free tiers change; numbers in docs carry the date they were checked.
- Screenshots come from the running app; the GIF is a labelled slideshow of them rather than a staged recording.

## First real LLM runs (2026-12-23)
- A baseline earns its keep: keyword rules beat a 7B model on seniority, English level and skills recall. The LLM won where meaning matters (business domain). Without labels the LLM would have looked "obviously better".
- Valid JSON says nothing about correct content: 200 of 200 answers passed the schema, and seniority was still right only 69-71% of the time.
- Ask for evidence quotes and check them against the text. One "Fluent English" quote came from the prompt's own few-shot example: few-shot content leaks into answers.
- A prompt that reads well can fail quietly: `answer_v1` refused about half the questions although the right vacancies were in its context, and once slipped into Chinese. Only running it over a question set showed that.
- Decide in code what code can decide. The question's language is detected and named in the prompt; "answer in the language of the question" was not reliable.
- Keep a second question set untouched while tuning a prompt, or the improvement is only about the questions you looked at.
- Laptop reality: a 5 GB LLM, a 2.3 GB embedding model and other people's containers do not fit together. Load models one after another, save finished answers, stop when the disk runs low.
- A metric can be 100% and blind: "every number occurs in the context" passed "Python (64%)" although 64 was a count. Reading the answers found it; then came a stricter check, a question set for it and a guard in the product.
- Check the checker: the new statistics metric first failed the deterministic template, which cannot be wrong. A job title with "100% Remote" was the cause.
