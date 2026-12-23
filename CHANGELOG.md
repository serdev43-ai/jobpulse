# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), entries derived from conventional commits.

## [Unreleased]

### Added
- Project scaffold: uv (Python 3.12), ruff, mypy strict, pytest markers, pre-commit with detect-secrets (gitleaks in CI).
- Docker Compose with Postgres 16 + pgvector, schemas `raw`, `core`, `analytics`, `dagster`.
- Settings via pydantic-settings, structlog JSON logging.
- GitHub Actions CI: lint + types, unit tests, integration tests against a pgvector service, secret scan.
- ADR 0001 (record decisions), ADR 0002 (Postgres + pgvector as single store).
- Extraction: provider-agnostic structured extraction (Ollama, Gemini, rules baseline, fake) with Pydantic validation and repair turns; versioned prompts; content-hash cache; `core.extractions`, `core.extraction_skills`, `core.skill_unmapped`, `core.llm_calls`; skill taxonomy seed (151 skills) with fuzzy normalisation; ADR 0004.
- Evaluation: labelling CLI with a stratified 50-item golden sample (labels pending), extraction accuracy report, model bake-off script.
- dbt project: staging/intermediate/marts for Q1–Q5 plus extraction quality, enforced contracts, grain/PII/relationship tests, source freshness, exposures, NBU FX seed; offline dbt build test on fixtures; ADR 0005; snapshot findings.
- Orchestration: Dagster assets for dlt ingestion (per source), core, extraction (multi-asset) and dbt models with daily UTC partitions and single-run backfills; blocking asset checks (duplicates, PII, empty day, extraction failure rate, versions) and warnings (volume 3σ, unmapped skills); freshness policy; retries; per-source and LLM pools; daily schedule (06:17 Kyiv), eager downstream automation; prompt-version, unmapped-skill and run-failure sensors with optional Telegram alerts; Docker image with webserver, daemon and one-shot migrations; `make materialize`, `make backfill`, `make dagster`; ADR 0006.

- Retrieval: section-aware chunking (en/uk/ru/de headings, header line, card chunk, `sections_v1`); bge-m3 dense embeddings via ONNX on CPU with a (chunk hash, model) cache; `core.chunks` with HNSW and an unaccent `simple` tsvector; full-text, vector and hybrid (RRF k=60, in SQL and Python) search with metadata filters; `make embed`; ADR 0007.
- RAG: `make ask` answers with `[n]` vacancy citations and an `[S1]` statistics block from the marts, citation post-check, `core.llm_calls` logging, `answer_v1` prompt for LLMs and a labelled extractive answerer without one.
- Evaluation: 28-question multilingual RAG golden set (rule-based draft, pending owner review), hit@5 / recall@10 / MRR for fulltext vs vector vs hybrid, 60-vacancy CI fixture with precomputed vectors, thresholds and an Eval workflow; `make eval`.
- Orchestration: `vacancy_chunks` and `vacancy_embeddings` assets with blocking coverage / PII checks and a vector-norm warning.

- Evaluation: multilingual-e5-large vs bge-m3 benchmark on 20 meaning-level queries; 50 extraction labels (assistant-made, marked as such); reviewed golden questions.
- Observability: Langfuse tracing for extraction and RAG behind a no-op facade with masking and truncation; optional self-hosted stack (`make obs-up`).
- Extraction: `extract_v2` prompt and `rules_v2` baseline, kept side by side with v1.
- Operations: blue/green embedding switch, weekly retention asset, `make ingest-abort-pending`; failure drills a–h with a runbook; cost and latency measurements.
- Serving: FastAPI (search, trends, co-occurrence, salaries, junior and AI shares, `/ask` with SSE) on a read-only role with rate-limited `/ask`; MCP server with four read-only tools; ADR 0008.
- UI: React + TypeScript dashboard (trends, salaries, search, ask) typed from `openapi.json`, demo mode from a static snapshot, deep links, Docker image and compose profile `app`.
- Demo and deploy: `make demo` from the committed fixture, `make demo-publish` to a Neon copy, Terraform for Neon and GitHub secrets, GitHub Pages workflow, frontend checks in CI.
- UI: the header links to the source code on GitHub.
- Docs: architecture overview, scaling to 100x, free-tier limits, final README with findings and evaluation.
- Evaluation: first real LLM runs (`qwen2.5:7b-instruct` in Ollama): extraction accuracy next to the rules, a skills score limited to the taxonomy, a verbatim check of evidence quotes, `--labelled` extraction trials.
- Evaluation: `make eval-answers`, deterministic RAG answer checks on 28 development, 20 held-out and 10 statistics questions, resumable, embedding model unloaded before the LLM loads.
- RAG: `answer_v2` prompt; answer language and refusal phrase are set in code instead of being left to the model.
- RAG: statistics guard; a model answer that refuses or misquotes the marts' percentages is replaced by the deterministic template.
- Data: snapshot of 2026-12-23 (147 canonical vacancies) in the findings, README and demo.

### Fixed
- UI: the Ask page said "Every claim cited" whenever an answer had any valid citation; it now counts sentences without one.
- The default User-Agent links to this repository instead of a placeholder address.
- HTTP dev cache writes are atomic and empty cache files are ignored; an empty or non-RSS feed body raises instead of yielding zero vacancies.
- Same-company re-posts of one role per country inside one source are now one duplicate group.
- PII: recruiter names in signature blocks are redacted.
- Double-escaped HTML entities (`&amp;amp;`) in DOU titles and companies are decoded.
- dlt packages that failed on a contract violation no longer block later loads (abort-pending).
- Docker: an empty `DAGSTER_HOME=` copied from `.env.example` no longer overrides the containers' Dagster home (fresh-clone crash loop).
- CI secret scan: two reviewed false positives (Dagster tag key, detect-secrets hashes) are allowlisted in `.gitleaks.toml`.
- README screenshot and GIF: the Trends charts were captured before their bars and lines were drawn.
