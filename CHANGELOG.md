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

### Fixed
- HTTP dev cache writes are atomic and empty cache files are ignored; an empty or non-RSS feed body raises instead of yielding zero vacancies.
- Same-company re-posts of one role per country inside one source are now one duplicate group.
