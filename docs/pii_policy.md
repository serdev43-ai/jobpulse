# PII policy

## What we collect
Public job postings from the sources in `docs/sources.md`: title, company, location, tags, salary fields if given, publication date, link, and the description text. We do not collect anything behind a login.

Job texts sometimes contain personal data of recruiters: names, emails, phone numbers, Telegram/WhatsApp/Viber links or handles, LinkedIn profile links.

## What we redact, and where
`jobpulse.clean.pii.redact` replaces them with tokens before any text leaves the raw layer:

| Data | Token |
|---|---|
| Emails, including `name [at] domain [dot] com` | `[EMAIL]` |
| Phones (+ prefix or Ukrainian `0XX` format, 9–15 digits) | `[PHONE]` |
| Telegram/WhatsApp/Viber links, `@handles`, LinkedIn `/in/` profiles | `[HANDLE]` |
| Names after a label ("Contact:", "Recruiter -", "HR:", "Контактна особа:", …) | `[NAME]` |

Not redacted: company names, company pages, vacancy URLs (needed for attribution and citations).

Redaction runs in `build_core` on title and description, so it applies before data reaches:
- `core.vacancies` and everything downstream (dbt marts, API, UI, demo);
- any LLM call (local Ollama or the optional Gemini free tier, whose inputs may be used by Google);
- Langfuse traces;
- embeddings and the vector index.

The function has ~30 unit tests in Ukrainian, Russian and English (`tests/unit/test_pii.py`), and integration tests assert that no email pattern reaches `core`. A dbt test and a Dagster asset check repeat the check on every build.

Known limits: names written without a label ("write to Olena") are not caught. Regexes favour precision on phones so salaries and years are kept.

## Where raw text lives
Only in `raw_<source>.jobs.description_raw` in the local database. The raw schema is never exposed through the API, UI, MCP server, demo database or fixtures.

## Retention
`python -m jobpulse.clean.retention` (`make retention`, scheduled daily from Phase 5):
- raw descriptions older than **90 days** (by publication date) are set to NULL;
- vacancies not seen for **180 days** get `archived_at` and are excluded from search, RAG and the API (kept in historical aggregates).

## Removal requests
If someone asks to remove their data:
1. Find rows: `SELECT vacancy_id FROM core.vacancies WHERE description_clean ILIKE '%<term>%'` and the same over `raw_<source>.jobs.description_raw`.
2. Null `description_raw` for those raw rows and delete the `core.vacancies` rows; extractions and chunks are removed with them (cascades from Phase 3/6).
3. Add a redaction pattern or a unit test so the case cannot reappear, rebuild core, and log the request (date, scope, no personal data) in `docs/runbook.md`.
