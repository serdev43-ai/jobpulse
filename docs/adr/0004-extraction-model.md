# 0004 — Extraction: provider-agnostic LLM, rules baseline, model choice

- Status: accepted (model choice pending measurements)
- Date: 2026-12-18

## Context
We turn vacancy text into `VacancyExtractionV1`. It must be reproducible (same input → same output), cheap ($0), measurable (accuracy on a labelled set) and safe to change (new prompt/model without losing old results). The development Mac currently has no Ollama installed and ~17 GB free disk, so the pipeline must also run without an LLM.

## Decisions
1. **Thin `LLMProvider` protocol** (Ollama default, Gemini optional, fake for tests), no LangChain/LlamaIndex: 1 method, easy to mock, nothing to upgrade.
2. **Structured outputs** (Ollama `format` = JSON schema, Gemini `response_json_schema`) + Pydantic validation + up to `LLM_MAX_ATTEMPTS` (3) calls with the validation error appended ("repair turn"). After that the row is `invalid` and is not retried automatically (temperature 0 would give the same answer); network failures are `failed` and are retried on the next run.
3. **Versioning and cache:** prompt version = file stem + sha256 of file content; cache key = (content_hash, prompt_version, model_id). Append-only `core.extractions`; dbt chooses the "current" version through vars.
4. **Rules baseline** (`rules-baseline | rules_v1`): taxonomy aliases + regexes, no LLM. It keeps the pipeline and marts running without Ollama and is the baseline every LLM must beat on the golden set. Its rows are labelled as such everywhere.
5. **Skill normalisation in Python** (`core.extraction_skills`, rebuilt from payloads on every run, no LLM calls) rather than a second implementation in dbt: one code path (exact alias → rapidfuzz ≥ 92 for keys of 4+ chars → unmapped), unit-tested, and taxonomy edits apply without re-extraction. dbt reads the table and the same seed CSV for `dim_skill`.
6. **Model:** candidates `qwen2.5:7b-instruct` and `llama3.1:8b` (≈ 4.7 / 4.9 GB, fit a 24 GB M4 Pro). Choose by: validation-failure rate and latency (`scripts/bakeoff_extraction.py`), then accuracy on the golden set (`make eval-extraction`).

## Measurements
| model | validation failures | latency mean / p95 | tokens in / out | field accuracy | skills F1 |
|---|---|---|---|---|---|
| rules-baseline | 2 / 109 on the first run (46 skills > schema limit 40, limit raised to 60), then 0 / 109 | n/a (no model call) | 0 / 0 | TBD (needs labels) | TBD |
| qwen2.5:7b-instruct | TBD | TBD | TBD | TBD | TBD |
| llama3.1:8b | TBD | TBD | TBD | TBD | TBD |

Ollama is not installed on the development machine yet; the LLM rows stay TBD until the bake-off runs.

## Consequences
- Switching provider or model is an env var; old rows stay for comparison and rollback.
- Gemini path is implemented per SDK docs but not exercised without a key (stated in its module).
