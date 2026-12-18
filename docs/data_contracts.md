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

Downstream tables (`core.extractions`, `core.llm_calls`, `core.chunks`, dbt marts) are added to this document as their phases land.
