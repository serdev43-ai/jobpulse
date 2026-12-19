# jobpulse — job-market intelligence for Data/AI engineers

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

jobpulse collects public Data/AI engineering vacancies (Ukraine + EU-remote) from RSS feeds and open job-board APIs, turns free-text vacancy descriptions into validated structured data with a local LLM, models market trends with dbt, and answers questions about the market with hybrid search + RAG that cites the original vacancies. It is built for a junior data engineer deciding what to learn and where to apply.

> Status: work in progress. Numbers, charts and screenshots appear here only once they are measured on real data.

## Business questions

| # | Question |
|---|---|
| Q1 | Which skills are most in demand per week, and which are rising or falling (last 4 weeks vs the 4 before)? |
| Q2 | Which skills co-occur (e.g. dbt with Snowflake vs BigQuery)? What stacks are typical? |
| Q3 | What salary ranges (USD/month) are offered by seniority and by skill? |
| Q4 | What share of vacancies is open to juniors, per week and per region (UA vs EU-remote)? |
| Q5 | How fast are AI skills (LLM, RAG, vector DBs, MCP…) growing inside DE vacancies? |
| Q6 | Free-text questions ("What should a junior DE learn for remote EU roles?") answered only from retrieved vacancies, with citations. |

## Architecture

```mermaid
flowchart LR
  S[Public RSS / JSON APIs] --> D[dlt pipelines]
  D --> R[(Postgres: raw_*)]
  R --> C[(core: vacancies)]
  C --> X[LLM extraction]
  X --> E[(core: extractions)]
  E --> T[dbt marts]
  C --> V[chunks + embeddings<br/>pgvector HNSW]
  V --> H[hybrid search + RAG]
  T --> H
  H --> A[FastAPI / MCP / React UI]
```

Diagram is updated as phases land. Details: [docs/architecture.md](docs/architecture.md) (TBD).

## How to run

Requirements: Docker, [uv](https://docs.astral.sh/uv/), GNU make. Optional: [Ollama](https://ollama.com) running natively for LLM extraction.

```bash
make setup   # uv sync + pre-commit + .env from .env.example
make up      # Postgres 16 + pgvector
make ci      # lint, types, tests

make ingest                   # RSS / public APIs → raw → core (rate-limited)
make extract PROVIDER=rules   # field extraction (rules baseline; PROVIDER=ollama with Ollama running)
make dbt-build                # seeds, marts, contracts and data tests
```

Orchestrated (Dagster, started by `make up`, UI on http://localhost:3000):

```bash
make materialize DAY=2026-12-18             # one UTC day: sources → core → extraction → marts
make backfill START=2026-12-12 END=2026-12-18  # one run for the whole range (one request per feed)
```

The daily schedule (06:17 Europe/Kyiv) ships stopped; switch it on in the UI to collect every day.

Search and grounded answers (bge-m3 on CPU; the first `make embed` downloads ~2.3 GB once):

```bash
make embed                                   # chunk + embed every canonical vacancy into pgvector
make ask Q="Which skills should a junior data engineer learn for remote EU roles?"
make ask Q="Віддалені вакансії з Airflow" ARGS="--region EU_REMOTE"
make eval                                    # retrieval metrics (dev + CI fixture gate) and extraction
```

Answers cite vacancies as `[n]` with their URLs and mart statistics as `[S1]`. Without a running
LLM the answerer is a labelled extractive template (`extractive_v1`); with `LLM_PROVIDER=ollama`
the `answer_v1` prompt is used. In Dagster, `vacancy_chunks` and `vacancy_embeddings` follow the
marts automatically.

`make help` lists every target. An optional Langfuse stack will live in `docker-compose.obs.yml` (`make obs-up`).

## Findings

Snapshot answers to Q1–Q5 with their caveats: [docs/findings.md](docs/findings.md).

## Docs

- [Project brief](docs/project-brief.md)
- [Chunking](docs/chunking.md) · [Evaluation](docs/evaluation.md) · [Vector query plan](docs/sql/explain_vector.md)
- [Architecture decision records](docs/adr/)

## License

MIT. Vacancy data belongs to the respective sources; see [docs/sources.md](docs/sources.md) for attribution.
