# Sources: robots.txt and terms review

Checked 2026-12-18. User-Agent: `jobpulse-portfolio/0.1 (+repo URL)`, 1 request / 2 s per host, at most daily runs.

| Source | Endpoint | Auth | robots.txt | Terms summary | Decision |
|---|---|---|---|---|---|
| DOU | `jobs.dou.ua/vacancies/feeds/?category=…` (RSS, ~25 latest per category, full text) | none | feeds path allowed | Rules §2.5 ban automated collection without consent; CC BY-NC-SA for published works. No RSS-specific rule. | **Use, RSS only** (owner's decision): 1 request per category per day, vacancy pages are never fetched, link back to every vacancy, public output limited to titles, links and snippets. Risk noted. |
| Djinni | `djinni.co/jobs/rss/?primary_keyword=…` (RSS, full text, no company) | none | `/jobs/rss` allowed | Terms page not found (404). | **Use, RSS only**, same limits as DOU. |
| Himalayas | `himalayas.app/jobs/api/search?q=&sort=recent&page=` (20/page) | none (optional key) | API allowed, `ai-input=yes` | Link back + "data from Himalayas" required; don't pass jobs to other boards/aggregators; responses cached ≤ 1–2 h. | **Use**, ≤ 5 pages per query, daily. |
| Arbeitnow | `arbeitnow.com/api/job-board-api` (300/page) | none | allowed | Link back required; non-commercial use; "don't abuse". | **Use**, remote roles only, ≤ 5 pages. |
| Remote OK | `remoteok.com/api` (latest ~100, element 0 = legal notice) | none | allowed; `ai-train=no` (we don't train) | Followed link back + mention "Remote OK" required; logo not allowed. | **Use**, one request per run. |
| Remotive | `remotive.com/api/remote-jobs` | none | **`/api/*` disallowed** | Docs invite use (≤ 4/day, attribution, no resubmission). | **Dropped**: robots.txt disallows the API path. |

Redistribution: public artifacts (repo, demo) contain titles, companies, links, dates, snippets ≤ 300 chars and our own aggregates. Full descriptions stay in the local database only. Committed fixtures are truncated to 300 chars and PII-redacted.

## Reference data: NBU exchange rates
- **What:** official UAH exchange rates (USD, EUR, GBP, PLN, SEK, CHF, CZK, DKK, NOK, CAD) on the first day of each month → `dbt/jobpulse/seeds/fx_rates_monthly.csv`.
- **Endpoint:** `https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?valcode=USD&date=YYYYMMDD&json` — documented open-data API of the National Bank of Ukraine, no key.
- **robots.txt (checked 2026-12-18):** `User-agent: *` / `Disallow:` (nothing disallowed).
- **Use:** ~10 requests per month via `scripts/fetch_nbu_fx.py` (shared polite client, rate-limited). Rates are public official data; the seed stores rate + date + source.

## Backfills and politeness
Dagster backfills run as **one run per range** (`BackfillPolicy.single_run()`, ADR 0006): a 7-day backfill fetches each feed once with a 7-day filter window, the same number of requests as a daily run. Feeds only list recent postings, so a backfill recovers what the feed still shows and nothing older. In development the HTTP cache (`HTTP_CACHE_DIR`, 6 h TTL) also absorbs repeated runs.
