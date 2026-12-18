# 0005 — dbt marts: grain, versions, FX and small-sample rules

- Status: accepted
- Date: 2026-12-18

## Context
Five business questions (README) are answered from `core.*` by dbt. The data is small (hundreds to a few thousand vacancies), extractions are versioned and append-only (ADR 0004), salaries come in 10+ currencies and three periods, and the public UI must not show statistics that are really one or two postings.

## Decisions
1. **Layers:** `stg_*` views (1:1, typed, no logic) → `int_*` views (current extraction, vacancy×skill bridge) → marts as tables with **enforced contracts** (column names and types) and declared grain tests.
2. **Tables, not incremental.** A full rebuild of all marts takes ~1 s at this size, and switching the current prompt/model must rewrite every row anyway. Incremental models would add merge logic and late-data edge cases for no gain. Revisit above ~1M vacancies.
3. **Current extraction via vars** `current_prompt_version` / `current_model_id` (env `DBT_CURRENT_PROMPT_VERSION` / `DBT_CURRENT_MODEL_ID`). Only extractions of the vacancy's *current* `content_hash` are used; a vacancy without one stays in `fct_vacancy` with `has_extraction = false` (no silent mixing of versions).
4. **Salary precedence:** structured listing fields from the source, then the extraction. **Normalisation:** USD per month; year ÷ 12, hour × 168; FX = NBU official rate on the first day of the posting month (seed `fx_rates_monthly`, refreshed by `scripts/fetch_nbu_fx.py`; months outside the seed use the nearest month). One public, free, documented source for every currency.
5. **Small-sample rules:** salary cells with n < 5 are dropped; co-occurrence pairs with < 3 joint postings are dropped; week-over-week share change is NULL unless both 4-week windows hold ≥ 20 vacancies. Growth is measured as *share* change (percentage points), so adding a source does not look like growth.
6. **Duplicates:** marts read canonical vacancies only. Same-company re-posts of one role per country inside one source count as one vacancy (ADR 0003 addendum), because they are one hiring need.
7. **No dbt packages.** The two tests we used from `dbt_utils` (grain and expression) are 5-line local generic tests; this keeps `dbt build` offline (CI and tests have no network).

## Consequences
- `make dbt-build` = seeds + models + 70+ tests; the integration test `tests/integration/test_dbt.py` runs the same build on fixture data in CI.
- Rollback of a bad prompt/model = change two vars and rebuild.

## Alternatives
- dbt incremental + `is_incremental()` merges — rejected (see 2).
- ECB reference rates — no UAH; NBU covers UAH and all the currencies we see.
- Python pandas for marts — rejected: dbt gives lineage, docs, contracts and tests for free and is what the target roles use.
