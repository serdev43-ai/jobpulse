# What changes at 100x

Today (2026-12-20): 113 canonical vacancies, a median of 3 new ones a day, 630 chunks, a 49 MB
database, one laptop. "100x" here means ~300 new canonical vacancies a day and ~11,000 in a
rolling window (63,000 chunks at the measured 5.6 chunks per vacancy). The numbers below are
linear extrapolations from measurements in [cost.md](cost.md), not load tests; where the
extrapolation is shaky it says so.

| Area | Today | At 100x (projected) | What would change |
|---|---|---|---|
| Sources | 5 public feeds, ~3 new canonical/day | 100x does not come from the same feeds: they list only recent postings | More sources and categories, each with a robots.txt / terms review first (docs/sources.md). Rate limits are per host, so hosts can run in parallel; one feed never gets more than 1 req / 2 s |
| Ingestion | dlt merge per source, daily partitions | Same shape; more pipelines | Unchanged design. Dagster pools already cap concurrency per source |
| Extraction (rules) | 18.8 ms / vacancy | ~6 s / day | Nothing |
| Extraction (LLM) | not run (no LLM yet) | ~600k input tokens / day (300 × 2,015 median), ~18M / month | Ollama seconds per vacancy are **TBD**; if one local model can't keep up, the content-hash cache already limits work to new or changed texts. Next levers: shorter few-shot block (60% of a call), batch API of a hosted model with prompt caching |
| Embeddings | 144 ms / chunk on CPU | ~4 min / day; one-off re-embed of 63k chunks ≈ 2.5 h | Fine on CPU for daily volume. A model switch uses the blue/green procedure (runbook h) and stays offline-friendly |
| Vector index | 630 vectors, HNSW 5.2 MB (Postgres ignores it at this size) | 63k vectors, ~250 MB of raw float32 vectors plus the index | Comfortable for pgvector HNSW. Tune `ef_search` with a recall test (not measured yet). `halfvec` would halve vector storage (not tried). A separate vector store only past ~10M vectors (ADR 0002) |
| Postgres | 49 MB (core 25 MB, dagster 11 MB) | ~1.5–3 GB (chunks ~21 KB each today; per-row index overhead shrinks at scale, so this is an upper estimate) | Still one instance. Retention already drops raw descriptions after 30 days. Partition `core.chunks` by month only if vacuum or index builds become slow |
| dbt | Full rebuild of every mart, seconds | Full rebuild still small (11k facts) | Make `fct_vacancy` and `int_vacancy_skills` incremental on `updated_at` if build time exceeds a few minutes |
| Orchestration | Docker Compose, 2 concurrent steps | Same, longer runs | Executor concurrency 2 → 4 on a bigger host. Dagster+ or a k8s run launcher only when there is more than one machine |
| Serving | One uvicorn process, `/ask` 6 req/min per client | Query embedding 15.7 ms, hybrid search one SQL query | Add a read replica or PgBouncer before adding app instances. Cache `/trends/*` responses per day (they change once a day) |
| Public demo | Static JSON on Pages (~140 KB), optional Neon DB | Static JSON grows with the number of examples, not with the corpus | Neon Free is 1 GB per project: publish marts and ≤ 300-char snippets only (already the case), and drop vectors or use `halfvec` if the copy outgrows it |
| Evaluation | 50 extraction labels, 28 + 20 retrieval questions | Same sets; drift is the risk | Re-sample the golden set per quarter; held-out set for prompt changes (drill g showed why) |
| Observability | `core.llm_calls` always; Langfuse optional | ~300 extraction traces / day | An extraction is one trace with one generation per attempt (1–3), about 2–4 Langfuse units; 300 / day × 30 × ~3 ≈ 27k units / month, inside the Hobby plan's 50k. RAG traces (several spans each) come on top, so sample them if usage grows, and keep `core.llm_calls` complete |

## What would not change

- One Postgres for relational, full-text and vector data (ADR 0002).
- Idempotent loads: merge keys, content hashes and versioned prompts make reruns free.
- PII redaction before `core`, any model or any trace.
- Public artifacts limited to titles, links, dates, ≤ 300-char snippets and aggregates.
