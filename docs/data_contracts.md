# Data contracts (v1)

Owner of every table: the jobpulse pipeline (repo owner). Breaking change = removing or renaming a column, changing its type or meaning, or changing the grain/key. Breaking changes need a new migration plus an ADR and a CHANGELOG entry; non-breaking changes (new nullable column, new allowed value documented here) only need the migration.

## raw_<source>.jobs (dlt)
- **Grain:** one row per source item (latest version). **PK:** `source_item_id` (feed guid / API id, source-scoped). **Write:** merge on PK.
- **Contract mode:** tables `evolve`, columns `freeze`, data_type `freeze` (ADR 0003).
- **Columns:** `source_item_id text!`, `url text!`, `title text!`, `company text`, `location_raw text`, `is_remote bool`, `tags json`, `salary_min double`, `salary_max double`, `salary_currency text`, `salary_period text` (month/year/hour), `published_at timestamptz!`, `description_raw text` (un-redacted, may contain PII), `text_completeness text` (full/summary), `fetched_at timestamptz!`, plus dlt's `_dlt_load_id`, `_dlt_id`.
- **Freshness:** loaded daily; `fetched_at` within 36 h for at least one source.
- **Access:** pipeline only. Never exposed.

## core.vacancies
- **Grain:** one row per vacancy per source. **PK:** `vacancy_id = sha256("<source>:<source_item_id>")`. **Unique:** (`source`, `source_item_id`).
- **Required:** `source`, `source_item_id`, `source_url`, `title`, `region`, `published_at`, `first_seen_at`, `last_seen_at`, `description_clean`, `text_completeness`, `lang`, `content_hash`, `dedup_key`, `is_canonical`.
- **Allowed values:** `region` ∈ {UA, EU_REMOTE, OTHER}; `lang` ∈ {uk, ru, en, de, other}; `text_completeness` ∈ {full, summary}.
- **Semantics:** `description_clean` and `title` are PII-redacted plain text. `content_hash = sha256(title + "\n" + description_clean)` changes only when text changes. `first_seen_at` never increases and `last_seen_at` never decreases across runs. `dup_group_id` = `vacancy_id` of the canonical row in the duplicate group; exactly one row per group has `is_canonical = true`. `archived_at` is set by retention.
- **Freshness:** `max(last_seen_at)` within 36 h (warn), 72 h (error).
- **Quality checks:** no duplicate `vacancy_id`; no email/phone patterns in `description_clean`; row count per day within 3σ of the trailing 14-day mean (warn).

## core.extractions
- **Grain:** one extraction of one text version by one prompt version and model. **PK:** (`vacancy_id`, `content_hash`, `prompt_version`, `model_id`). FK `vacancy_id` → core.vacancies (cascade).
- **Required:** `provider`, `status` ∈ {ok, invalid, failed}, `attempts` ≥ 0, `extracted_at`; `payload` is NOT NULL iff `status = ok` (enforced by a CHECK).
- **Semantics:** append-only. A new prompt or model version writes new rows; only `invalid`/`failed` rows may be overwritten for the same key; an `ok` row never changes. `payload` validates against `docs/schemas/extraction_v1.json`. `prompt_version` = `<file>@<sha256[:10]>`; `rules_v1` / `rules-baseline` = keyword baseline.
- **Quality checks:** validation failure rate < 10% (error), unmapped skill rate < 15% (warn), every row has prompt_version and model_id.

## core.extraction_skills
- **Grain:** extraction × raw skill string. **PK:** extraction key + `raw_skill`. Rebuilt from ok payloads on every extraction run (no LLM calls).
- `skill_id` references the seed `skill_taxonomy.csv` (NULL when unmapped); `match_method` ∈ {exact, fuzzy, unmapped}.

## core.skill_unmapped
- **Grain:** normalised raw skill not in the taxonomy. **PK:** `raw_skill_key`. Rebuilt every run; reviewed to extend the taxonomy.

## core.llm_calls
- **Grain:** one provider call (or cache hit). **PK:** `call_id` (uuid).
- `purpose` ∈ {extract, answer, judge, embed}; `status` ∈ {ok, invalid, error, cache_hit}; tokens/latency are 0 for cache hits; `est_cost_usd` = 0 for local models, list-price estimate for API providers when prices are configured, NULL when unknown. `trace_id` links to Langfuse (Phase 7).

Downstream tables (`core.chunks`, dbt marts) are added to this document as their phases land.
