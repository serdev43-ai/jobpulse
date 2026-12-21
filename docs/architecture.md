# Architecture

One Postgres database, one Python package, one Dagster code location. Everything runs on a
laptop with `make up`; nothing needs a paid service.

```mermaid
flowchart LR
  subgraph Sources["Public feeds (RSS / JSON, rate-limited)"]
    DOU[DOU] & DJ[Djinni] & HI[Himalayas] & AR[Arbeitnow] & RO[Remote OK]
  end
  Sources --> DLT[dlt pipelines<br/>contracts, merge keys]
  DLT --> RAW[(raw_* schemas)]
  RAW --> CORE[(core.vacancies<br/>HTML→text, PII redaction,<br/>dedup, language)]
  CORE --> EXT[extraction<br/>rules / Ollama / Gemini<br/>Pydantic + repair]
  EXT --> CEXT[(core.extractions<br/>core.extraction_skills)]
  CEXT --> DBT[dbt: staging → fct/dim → marts]
  CORE --> DBT
  DBT --> MARTS[(analytics.mart_*)]
  CORE --> CHK[chunking sections_v1]
  CHK --> EMB[bge-m3 ONNX<br/>embedding cache]
  EMB --> PGV[(core.chunks<br/>pgvector HNSW + tsvector)]
  PGV --> HYB[hybrid search<br/>RRF k=60]
  MARTS --> RAG[RAG: stats block + citations]
  HYB --> RAG
  MARTS --> SRV[serving.queries]
  HYB --> SRV
  RAG --> SRV
  SRV --> API[FastAPI :8010]
  SRV --> MCP[MCP server stdio]
  SRV --> DEMO[demo_export JSON]
  API --> UI[React UI]
  DEMO --> PAGES[GitHub Pages demo]
  DAG{{Dagster: partitions, checks,<br/>schedules, sensors}} -.orchestrates.-> DLT & CORE & EXT & DBT & EMB & DEMO
  LF{{Langfuse tracing<br/>optional}} -.spans.-> EXT & RAG
```

## Components

| Component | Code | Responsibility | Key guarantees |
|---|---|---|---|
| Ingestion | `ingestion/` | One dlt source per feed; honest User-Agent, 1 req / 2 s, `Retry-After`, dev cache | Merge on `source_item_id`; columns and types frozen (contract violation fails the load); 3-day incremental lag |
| Core | `clean/` | HTML → text, entity decoding, PII redaction, language, content hash, deduplication | Deterministic IDs; rerun = same rows; redaction unit-tested; nothing un-redacted leaves `raw_*` |
| Extraction | `extraction/` | Structured fields per vacancy (seniority, English, remote, domain, salary, skills) | Keyed by (vacancy, content hash, prompt version, model); Pydantic validation with repair turns; every call in `core.llm_calls` |
| Marts | `dbt/jobpulse` | Facts, dimensions, Q1–Q5 marts, extraction quality | Enforced contracts, grain / PII / relationship tests, n ≥ 5 for salary cells |
| Retrieval | `embeddings/`, `retrieval/` | Section-aware chunks, bge-m3 vectors, full text, hybrid RRF, grounded answers | Embedding cache by (text hash, model); blue/green model switch; citation post-check |
| Orchestration | `orchestration/` | Daily partitions, backfills, asset checks, sensors (prompt version, unmapped skills, failures), retention | Blocking checks stop bad days; executor limited to 2 processes |
| Serving | `serving/`, `api/`, `mcp_server/` | One query layer for REST, MCP and the static demo | Read-only DB role; 20-result cap for MCP; token bucket on `/ask` |
| UI | `frontend/` | Trends, salaries, search, ask | Client typed from `openapi.json`; same code in live and demo mode |
| Observability | `obs/` | Langfuse spans for extraction and RAG, masked and truncated | No-op without keys; `core.llm_calls` stays the source of truth |
| Infra | `infra/terraform`, `.github/workflows` | GitHub secrets and branch protection, Neon demo DB, CI, Pages | CI never applies Terraform; Pages builds only from the committed snapshot |

## Data flow and storage

| Schema | Written by | Contents | Public? |
|---|---|---|---|
| `raw_<source>` | dlt | Feed items as received (descriptions purged after 30 days by retention) | No |
| `core` | build_core, extractor, indexer | Vacancies (redacted), extractions, chunks + vectors, LLM call log | Snippets only (`make demo-publish`) |
| `analytics` | dbt | Staging views, `fct_vacancy`, `dim_skill`, marts | Yes (aggregates and titles/links) |
| `dagster` | Dagster | Run and event storage | No |

## Design decisions

| ADR | Decision |
|---|---|
| [0001](adr/0001-record-architecture-decisions.md) | Record decisions as ADRs |
| [0002](adr/0002-postgres-pgvector-single-store.md) | Postgres + pgvector as the single store |
| [0003](adr/0003-ingestion-contracts-dedup-language.md) | dlt contracts, deduplication, language detection |
| [0004](adr/0004-extraction-model.md) | Provider-agnostic extraction with validation, repair and caching |
| [0005](adr/0005-dbt-marts.md) | dbt marts, contracts and tests |
| [0006](adr/0006-dagster-orchestration.md) | Dagster assets, partitions, checks and automation |
| [0007](adr/0007-embeddings-hybrid-retrieval-rag.md) | bge-m3, hybrid retrieval with RRF, grounded answers |
| [0008](adr/0008-serving-api-and-mcp.md) | Shared serving layer behind FastAPI and MCP, read-only role |
| [0009](adr/0009-static-demo-and-optional-neon.md) | Static demo on GitHub Pages, optional Neon copy |

Related: [data contracts](data_contracts.md) · [PII policy](pii_policy.md) ·
[sources and terms](sources.md) · [chunking](chunking.md) · [evaluation](evaluation.md) ·
[runbook](runbook.md) · [cost](cost.md) · [scaling 100x](scaling_100x.md) · [MCP](mcp.md).
