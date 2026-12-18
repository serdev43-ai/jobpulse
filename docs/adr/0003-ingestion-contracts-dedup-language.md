# 0003 — Ingestion: dlt contracts, incremental cursors, dedup and language detection

- Status: accepted
- Date: 2026-12-18

## Context
Five public sources with different shapes (RSS, JSON arrays, paged JSON). Feeds are small (25–300 items per request), items arrive late, the same vacancy is posted on several boards, and texts are in Ukrainian, Russian, English and German.

## Decisions

**One dlt resource per source, all mapped to the same 15 declared columns** (`RAW_COLUMNS`). Mapping only renames fields; JSON values keep the type the API sent.

**Schema contract per raw table: `tables: evolve, columns: freeze, data_type: freeze`.**
- `evolve` (tables): a new source creates its `jobs` table on first run.
- `freeze` (columns): columns are declared up front, so a new upstream field can never widen our table. Discovery happened before coding (real samples in `tests/fixtures/sources/`), so there was no need for an "evolve during discovery" phase.
- `freeze` (data_type): if an API starts sending text where we expect a number, dlt raises `DataValidationError` and the load stops, instead of silently creating a variant column that breaks marts later. Covered by `test_changed_data_type_violates_contract`.
- Other modes considered: `discard_row` (silently loses data), `discard_value` (silently nulls fields). Loud failure is better for a pipeline with asset checks and a runbook.

**Incremental cursor on `published_at` (`last_value_func=max`, `lag` = 3 days), merge on `source_item_id`.** The lag re-reads the last three days, so a vacancy published earlier but visible only now is still loaded; merge on the primary key makes the overlap harmless. Backfills (`--since`) use a stateless window (`initial_value` + `end_value`) and never move the stored cursor. For paged APIs we also stop paging once a page is older than the cursor, with a hard page cap per run.

**Dedup = union-find over pairs from SQL.** A pair is a duplicate if `content_hash` is equal, or if the sources differ, publication dates are within ±7 days and the `pg_trgm` similarity of `dedup_key` (normalised company + title, legal suffixes removed) is ≥ 0.8. Canonical row = earliest `first_seen_at` (ties → smallest id); `dup_group_id` = canonical id, so it is stable across reruns. 0.8 was picked by checking today's data: it joins "Brainstack"/"BrainStack" and "Kyivstar.Tech"/"Kyivstar" postings of the same role, and no false merges were seen in 111 rows. Revisit with more data.

**Language detection is a heuristic**, not lingua/fastText: Cyrillic share ≥ 30% → uk vs ru by letters unique to each alphabet (і ї є ґ vs ы э ъ ё); otherwise en vs de by umlauts and stop words. It needs no model download, is easy to explain and test, and covers our 4 languages. Weakness: very short Cyrillic texts without distinctive letters default to `uk`.

## Consequences
- Upstream type drift fails loudly; recovery steps are in `docs/runbook.md`.
- Every rerun of any window is idempotent (tested twice end to end).
- Dedup recomputes over the whole table each run: O(n²) worst case, fine below ~100k rows thanks to the trigram index; at 100x it needs blocking by week (see `docs/scaling_100x.md`).

## Addendum (2026-12-18): same-source re-posts
Himalayas and Arbeitnow list one role once per country (e.g. one Staff ML Engineer role posted for 5 countries with 5 currencies). These now form one duplicate group when the company is known and equal, the title-based `dedup_key` is ≥ 0.8 similar and the dates are within 7 days. Sources without company names (Djinni RSS) are never merged on title alone: "Senior Data Engineer" from two anonymous posts are two employers. Covered by `tests/integration/test_dedup.py`.
