# Project brief — jobpulse

**jobpulse — AI Data Engineering: Job-Market Intelligence + RAG.** Continuously collect public Data/AI-engineering vacancies (Ukraine + EU-remote), turn unstructured vacancy text into validated structured data with an LLM, model market trends with dbt, and serve retrieval-augmented Q&A plus a trends API (FastAPI + MCP server) with a small React + TypeScript UI.

## Consumer and questions
A junior data engineer (and career coaches / bootcamp mentors) deciding what to learn and where to apply.

| # | Question | Answered by |
|---|---|---|
| Q1 | Most demanded skills per week; rising/falling (4 weeks vs previous 4) | `mart_skill_demand_weekly` |
| Q2 | Which skills co-occur; typical stacks | `mart_skill_cooccurrence` |
| Q3 | Salary ranges (USD/month) by seniority and skill | `mart_salary_bands` |
| Q4 | Share of junior-accessible vacancies per week and region | `mart_junior_share_weekly` |
| Q5 | Growth of AI skills (LLM, RAG, vector DBs, MCP…) inside DE vacancies | `mart_ai_skill_trend` |
| Q6 | Free-text questions answered only from retrieved vacancies, with citations | RAG (`/ask`, MCP `ask_job_market`) |

## Sources (verified in `docs/sources.md`)
Ukraine: DOU jobs RSS, Djinni RSS (if public and allowed). EU/global remote: Remotive, RemoteOK, Himalayas, Arbeitnow public APIs.

## Architecture
```
Sources (RSS / public JSON APIs)
  → dlt pipelines (rate-limited, incremental, schema contracts, merge on PK)
  → Postgres 16 + pgvector
      raw_<source>  dlt landing tables
      core          vacancies, extractions, llm_calls, chunks (+ embeddings, tsvector)
      analytics     dbt staging / intermediate / marts
  → LLM structured extraction (Pydantic, repair retries, content-hash cache, versioned prompt+model per row)
  → dbt marts + tests + contracts
  → embeddings (bge-m3 / multilingual-e5) → pgvector HNSW
  → hybrid retrieval (FTS + vector, RRF) → RAG with citations + mart statistics block
  → evaluation (golden set, retrieval metrics, extraction accuracy on 50 hand-labeled vacancies) in CI
  → FastAPI, MCP server, React + TS UI
Orchestration: Dagster assets (daily partitions, sensors, checks, retries)
Observability: structlog, asset checks, Langfuse (optional), core.llm_calls
IaC: Terraform (optional) for Neon + GitHub secrets
```

## Data model (grain → key)
- `raw_<source>.jobs` — one row per source item; PK `source_item_id`; merge.
- `core.vacancies` — one row per vacancy; PK `vacancy_id = sha256(source:source_item_id)`; PII-redacted `description_clean`, `content_hash`, `dup_group_id`, `is_canonical`.
- `core.extractions` — PK `(vacancy_id, content_hash, prompt_version, model_id)`; append-only.
- `core.llm_calls` — one row per LLM/embedding call; PK `call_id`.
- `core.chunks` — PK `chunk_id = sha256(vacancy_id, chunk_index, content_hash, chunker_version)`.
- `analytics.*` — staging, `int_vacancy_skills` (vacancy × skill), `dim_skill`, `fct_vacancy`, marts above.

Full contracts: `docs/data_contracts.md`.

## Phases
1. Scaffolding, Docker, CI
2. Ingestion with dlt (contracts, incremental, PII, dedup)
3. LLM structured extraction (versioned, cached, measured)
4. dbt modeling, data quality, contracts
5. Dagster orchestration
6. Embeddings, hybrid search, RAG, evaluation in CI
7. Observability, failure drills, runbook
8. FastAPI, MCP server, React UI
9. IaC, demo deploy, final docs
