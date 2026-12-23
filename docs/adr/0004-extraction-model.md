# 0004 — Extraction: provider-agnostic LLM, rules baseline, model choice

- Status: accepted; model choice measured on 2026-12-23
- Date: 2026-12-18

## Context
We turn vacancy text into `VacancyExtractionV1`. It must be reproducible (same input → same output), cheap ($0), measurable (accuracy on a labelled set) and safe to change (new prompt/model without losing old results). When this was decided the development Mac had no Ollama and ~17 GB of free disk, so the pipeline must also run without an LLM.

## Decisions
1. **Thin `LLMProvider` protocol** (Ollama default, Gemini optional, fake for tests), no LangChain/LlamaIndex: 1 method, easy to mock, nothing to upgrade.
2. **Structured outputs** (Ollama `format` = JSON schema, Gemini `response_json_schema`) + Pydantic validation + up to `LLM_MAX_ATTEMPTS` (3) calls with the validation error appended ("repair turn"). After that the row is `invalid` and is not retried automatically (temperature 0 would give the same answer); network failures are `failed` and are retried on the next run.
3. **Versioning and cache:** prompt version = file stem + sha256 of file content; cache key = (content_hash, prompt_version, model_id). Append-only `core.extractions`; dbt chooses the "current" version through vars.
4. **Rules baseline** (`rules-baseline | rules_v1`): taxonomy aliases + regexes, no LLM. It keeps the pipeline and marts running without Ollama and is the baseline every LLM must beat on the golden set. Its rows are labelled as such everywhere.
5. **Skill normalisation in Python** (`core.extraction_skills`, rebuilt from payloads on every run, no LLM calls) rather than a second implementation in dbt: one code path (exact alias → rapidfuzz ≥ 92 for keys of 4+ chars → unmapped), unit-tested, and taxonomy edits apply without re-extraction. dbt reads the table and the same seed CSV for `dim_skill`.
6. **Model:** candidates `qwen2.5:7b-instruct` and `llama3.1:8b` (≈ 4.7 / 4.9 GB, fit a 24 GB M4 Pro). Choose by: validation-failure rate and latency (`scripts/bakeoff_extraction.py`), then accuracy on the golden set (`make eval-extraction`).

## Measurements (2026-12-23, M4 Pro 24 GB, 50 assistant-made labels)
| model, prompt | calls | invalid JSON | latency mean / p95 | tokens in / out (mean) | seniority | English | domain | salary ±10% | taxonomy skills F1 |
|---|---|---|---|---|---|---|---|---|---|
| rules-baseline, rules_v1 | 147 | 0 | 18.8 ms | 0 / 0 | 96% | 82% | 24% | 80% | 89% |
| qwen2.5:7b-instruct, extract_v1 | 150 | 0 | 12.9 s / 22.8 s | 1,961 / 407 | 69% | 69% | 57% | 92% | 80% |
| qwen2.5:7b-instruct, extract_v2 | 50 | 0 | 13.9 s / 21.7 s | 2,387 / 428 | 71% | 71% | 65% | 96% | 81% |

On the very first run the rules produced 2 invalid rows of 109 (46 skills against a schema limit of
40); the limit was raised to 60. `llama3.1:8b` was not run: a second 4.9 GB model did not fit next
to the other work on this disk.

## Outcome
- **Rules stay the default.** They win on seniority, English level and skills recall, cost
  milliseconds and need no 5 GB model. An LLM is not adopted because it is an LLM.
- **The LLM clearly wins on domain** (57-65% vs 24-34%). Per-field routing is the next candidate,
  after a held-out label set exists: both v2 prompts were written while looking at these 50 items.
- The marts can already be switched with `DBT_CURRENT_PROMPT_VERSION` / `DBT_CURRENT_MODEL_ID`;
  both models' rows sit side by side in `core.extractions`.

## Consequences
- Switching provider or model is an env var; old rows stay for comparison and rollback.
- Gemini path is implemented per SDK docs but not exercised without a key (stated in its module).
