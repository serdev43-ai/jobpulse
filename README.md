# jobpulse: job-market intelligence for Data/AI engineers

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
[![Eval](../../actions/workflows/eval.yml/badge.svg)](../../actions/workflows/eval.yml)

A junior data engineer in Ukraine has two questions: *what should I learn*, and *where can I
apply*. Job boards answer neither; they list postings one at a time. jobpulse collects public
Data/AI vacancies (Ukraine + EU-remote) from RSS feeds and open job-board APIs, turns free-text
descriptions into validated structured fields, models weekly trends with dbt, and answers
free-text questions with hybrid search + RAG that cites the original vacancies.

![Demo: trends, salaries, search, a cited answer and the Dagster lineage](docs/img/demo.gif)

<sub>Slideshow of real screenshots, not a screen recording: the demo build on 2026-12-23, Dagster on 2026-12-20.</sub>

- **Live demo:** <https://serdev43-ai.github.io/jobpulse/>, a static snapshot; Search and Ask
  replay recorded example queries (see [Deploy](#deploy)).
- **Run it yourself:** `make setup && make up && make demo`, no account or key needed. In a
  fresh clone on 2026-12-21 the first `make up` (image build) took 4 min and `make demo` 12 s.

## Business questions and current answers

Snapshot of 2026-12-23: 147 canonical vacancies (Ukraine 87, EU-remote 60) published
2026-11-19 … 2026-12-23. That is a small sample from a few weeks of collection; read every
number as indicative. Full notes and caveats: [docs/findings.md](docs/findings.md).

| # | Question | Answer today |
|---|---|---|
| Q1 | Which skills are most in demand? | Python 78%, SQL 68%, ETL/ELT 54%, CI/CD 46%, data quality 40% of vacancies (last 4 weeks). Rising and falling skills appear once both 4-week windows hold ≥ 20 vacancies |
| Q2 | Which skills go together? | Java + Scala (lift 15.2), Grafana + Prometheus (13.3), Hudi + Iceberg (11.2), LangChain + OpenAI API (11.0), ≥ 5 joint postings each |
| Q3 | What salaries are offered? | Only 16 vacancies state one: median USD 4,300/month (p25 1,513, p75 7,161). Cells below n = 5 are suppressed |
| Q4 | How many vacancies are open to juniors? | 5 of 147 (3.4%): Ukraine 2 of 87, EU-remote 3 of 60 |
| Q5 | How common are AI skills in DE vacancies? | 48% ask for at least one (LLM, AI agents, RAG, MCP …); the source mix leans to AI/ML categories, so this overstates it |
| Q6 | Free-text questions, answered only from retrieved vacancies | Every answer links its vacancies `[n]` or the aggregate `[S1]`; [try it](https://serdev43-ai.github.io/jobpulse/#ask) |

<img src="docs/img/ui-ask.png" alt="Ask page: answer with [S1] statistics and numbered vacancy citations" width="720">

## Architecture

```mermaid
flowchart LR
  S[Public RSS / JSON APIs] --> D[dlt: contracts, merge keys]
  D --> R[(raw_*)]
  R --> C[(core.vacancies<br/>PII redacted, deduplicated)]
  C --> X[extraction<br/>rules / Ollama / Gemini]
  X --> E[(core.extractions)]
  E --> T[dbt marts]
  C --> V[chunks + bge-m3<br/>pgvector HNSW + tsvector]
  V --> H[hybrid search + RAG]
  T --> H
  H --> A[FastAPI · MCP · React · static demo]
  O{{Dagster}} -.-> D & C & X & T & V
```

One Postgres 16 holds raw, core, analytics, vectors and Dagster state. Component table, storage
layout and the ADR index: [docs/architecture.md](docs/architecture.md).

![Dagster global asset lineage](docs/img/dagster-lineage.png)

## Tech choices

| Choice | Why | ADR |
|---|---|---|
| Postgres + pgvector, one store | Hybrid search is one SQL query joined to metadata; one thing to back up; laptop-sized | [0002](docs/adr/0002-postgres-pgvector-single-store.md) |
| dlt with frozen contracts | Merge keys and schema contracts out of the box; a type change fails the load instead of corrupting a table | [0003](docs/adr/0003-ingestion-contracts-dedup-language.md) |
| Provider-agnostic extraction (rules, Ollama, Gemini) | $0 by default, Pydantic validation with repair turns, cache keyed by content hash + prompt version + model | [0004](docs/adr/0004-extraction-model.md) |
| dbt with enforced contracts | Marts are the API's and the RAG's source of statistics; tests for grain, PII and relationships | [0005](docs/adr/0005-dbt-marts.md) |
| Dagster assets | Daily partitions, single-run backfills (one request per feed), blocking checks, lineage across dlt + Python + dbt | [0006](docs/adr/0006-dagster-orchestration.md) |
| bge-m3 (ONNX, CPU) + RRF | Multilingual uk/ru/en; beat multilingual-e5-large on recall@10 (0.534 vs 0.444); RRF needs no score calibration | [0007](docs/adr/0007-embeddings-hybrid-retrieval-rag.md) |
| One serving layer for REST, MCP and the static demo | The same queries answer the UI, MCP clients and the Pages snapshot; read-only DB role | [0008](docs/adr/0008-serving-api-and-mcp.md) |
| Static demo on Pages, Neon optional | $0, no card, nothing beyond snippets and aggregates is published; works with every backend down | [0009](docs/adr/0009-static-demo-and-optional-neon.md) |

## How to run

Requirements: Docker (~1 GB free for Postgres + Dagster; the API adds ~2.5 GB), [uv](https://docs.astral.sh/uv/), GNU make,
Node 26 for the UI. Optional: [Ollama](https://ollama.com) natively for LLM extraction.

```bash
make setup     # uv sync, pre-commit, .env from .env.example
make up        # Postgres + pgvector, migrations, Dagster (UI http://localhost:3000)
make demo      # committed 60-vacancy fixture → core → extraction → index → dbt (no network)
```

Then pick a front end:

```bash
make api                              # REST on http://127.0.0.1:8010/docs (first search loads bge-m3, ~2.3 GB once)
make frontend-install frontend-dev    # UI on http://127.0.0.1:5173
make mcp                              # MCP server on stdio; client setup in docs/mcp.md
make ask Q="Which skills should a junior data engineer learn for remote EU roles?"
```

Real data instead of the fixture (rate-limited, one request per feed per day):

```bash
make ingest                    # feeds → raw → core
make extract PROVIDER=rules    # or PROVIDER=ollama with Ollama running
make dbt-build && make embed
make materialize DAY=2026-12-18                 # the same, orchestrated, for one UTC day
make backfill START=2026-12-12 END=2026-12-18   # one run for the range
```

`make help` lists every target; [docs/runbook.md](docs/runbook.md) covers operations.

## Data contracts, PII and attribution

- **Contracts:** dlt freezes columns and types per source; dbt enforces model contracts on every
  mart; asset checks block a day with duplicates, PII, zero rows or a high extraction failure
  rate. Details: [docs/data_contracts.md](docs/data_contracts.md).
- **PII:** emails, phones, messenger handles and links, and recruiter names are redacted while
  `core` is built, before any model, trace or embedding sees the text. Redaction is unit-tested,
  and checks re-scan `core`, chunks and the demo export. [docs/pii_policy.md](docs/pii_policy.md).
- **Sources:** robots.txt and terms reviewed per source ([docs/sources.md](docs/sources.md));
  Remotive was dropped because robots.txt disallows its API. DOU and Djinni are read through
  RSS only, one request per category per day; vacancy pages are never fetched.
- **Public output** (this repo, the demo, the Neon copy) has titles, companies, links, dates,
  snippets ≤ 300 characters and aggregates only; every result links to the original posting.

## Evaluation

All numbers measured, dates in [docs/evaluation.md](docs/evaluation.md). Labels were made by an
AI model, not by a person, and are marked `labeled_by: "assistant"`; the owner
has not reviewed them yet.

**Extraction: keyword rules or a local LLM?** 50 labelled vacancies:

| extractor | seniority | English | remote | domain | salary ±10% | taxonomy skills P / R / F1 | per vacancy |
|---|---|---|---|---|---|---|---|
| **rules_v1 (default)** | **96%** | **82%** | **82%** | 24% | 80% | 87% / 91% / **89%** | 19 ms |
| qwen2.5:7b, extract_v1 | 69% | 69% | 78% | 57% | **92%** | 93% / 70% / 80% | 12.9 s |
| qwen2.5:7b, extract_v2 | 71% | 71% | 80% | **65%** | 96%* | 94% / 71% / 81% | 13.9 s |

The LLM returned schema-valid JSON on every one of 200 calls, and it understands the business
domain far better. It also guesses levels the text does not state, so **the rules stayed the
default** and the marts are built from them. Per-field routing is the next experiment.
<sub>* v2 prompts (also `rules_v2`: salary 98%, English 88%) were written after reading mistakes on
these same 50 items, so their gain is optimistic.</sub>

**Retrieval**, top 10 distinct vacancies:

| set | mode | hit@5 | recall@10 | MRR@10 |
|---|---|---|---|---|
| 28 tool-name questions (en/uk/ru), dev data | fulltext | 0.821 | 0.615 | 0.715 |
| | vector | 0.893 | 0.484 | 0.806 |
| | **hybrid** | **0.929** | **0.627** | **0.861** |
| 20 meaning-level questions | fulltext | 0.650 | 0.235 | 0.501 |
| | **vector** | **0.900** | **0.534** | **0.777** |
| | hybrid | 0.900 | 0.471 | 0.773 |

Hybrid wins when a question names tools; vector alone wins on paraphrases. A query router or
weighted fusion is the next experiment. A 60-vacancy fixture gates CI (thresholds in
`evaluation/thresholds.yaml`).

**RAG answers** from `qwen2.5:7b`, scored by deterministic checks, no LLM judge:

| questions | prompt | answered | grounded | cited vacancies relevant | right language |
|---|---|---|---|---|---|
| 28 golden | answer_v1 | 44% | 62% | 73% | 38% |
| | **answer_v2** | **85%** | **100%** | **85%** | **87%** |
| 20 held-out | answer_v1 | 56% | 82% | 36% | 45% |
| | **answer_v2** | **78%** | **100%** | **70%** | **71%** |

On 10 questions about statistics the model was right only 5 times: it wrote "Python (64%)" where
64 was the count and the share was 80%. `ask()` now verifies every percentage against the marts
and falls back to a deterministic template. The demo shows template answers, not model output.


## Failure drills

Seven failures are drilled against a test database (`make drills`), each with a runbook entry.
Two found real bugs:

- **Schema drift (b):** after fixing a type change, the rerun *still* failed. dlt keeps the
  failed load package and retries it before reading new data. Now `make ingest-abort-pending`
  drops it, and the runbook says so.
- **Source returns 429/503 (a):** the HTTP backoff base was hard-coded, so the drill took
  minutes; it is now a setting. The DOU feed recovered 503 → 429 → 200; Himalayas failed
  cleanly with 0 partial rows; reruns left 9 rows, 9 distinct.

Others: LLM down mid-run, invalid JSON / impossible salary, late-arriving data, prompt change,
and a blue/green embedding-model switch. [docs/runbook.md](docs/runbook.md).

## Trade-offs and limitations

- **Small sample.** 147 vacancies over a few weeks: shares are indicative, and trends need about
  two months of daily collection.
- **The default marts use keyword rules**, not the LLM: better on most fields, weak on domain (24%).
- **Assistant-made labels.** One annotator who also wrote the rules; owner review pending
  (`make label`).
- **Source mix** leans to AI/ML categories, inflating Q5.
- **Single machine.** Postgres, Dagster and the API share one Docker host; the API with bge-m3
  needs ~2.5 GB, and self-hosted Langfuse ~3 GB (not started here for memory reasons).
- **Salaries** in 16 of 147 vacancies; most cells are suppressed by design.

## Scaling and cost

$0 as built: local Docker, CPU embeddings, free GitHub Actions and Pages for a public repository,
optional Neon Free and Langfuse Hobby. Measured per-step costs and the free-tier limits are in
[docs/cost.md](docs/cost.md); what breaks first at 100x volume and what would change is in
[docs/scaling_100x.md](docs/scaling_100x.md).

## Deploy

- **Pages:** `.github/workflows/pages.yml` builds the UI in demo mode from the committed
  snapshot `frontend/public/demo/` and deploys it on push to `main` and weekly. Enable Pages
  with the "GitHub Actions" source in the repository settings.
- **Demo database (optional):** `infra/terraform/` creates a Neon Free project and the GitHub
  secrets; `make demo-publish` copies marts and ≤ 300-char snippets into it.
  [infra/terraform/README.md](infra/terraform/README.md).

## Roadmap

1. Per-field extraction routing (domain from the LLM, the rest from rules) on a held-out label set.
2. Owner review of the 50 extraction labels and the RAG golden set.
3. Daily collection for two months so the trend marts have both windows.
4. Query-type routing or weighted fusion for hybrid search.

## Docs

[Architecture](docs/architecture.md) · [Findings](docs/findings.md) ·
[Evaluation](docs/evaluation.md) · [Runbook](docs/runbook.md) · [Cost](docs/cost.md) ·
[Scaling 100x](docs/scaling_100x.md) · [Sources](docs/sources.md) ·
[PII policy](docs/pii_policy.md) · [Data contracts](docs/data_contracts.md) ·
[Chunking](docs/chunking.md) · [MCP](docs/mcp.md) · [ADRs](docs/adr/) ·
[Learning log](docs/learning-log.md) · [Changelog](CHANGELOG.md)

## License and attribution

Code: MIT. Vacancy data belongs to its sources: [DOU](https://jobs.dou.ua/),
[Djinni](https://djinni.co/), [Himalayas](https://himalayas.app/),
[Arbeitnow](https://www.arbeitnow.com/) and [Remote OK](https://remoteok.com/). Every vacancy
shown links to the original posting. Exchange rates: National Bank of Ukraine open data.
