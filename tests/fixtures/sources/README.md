# Source fixtures

Real responses captured on 2026-12-18, reduced by `scripts/make_source_fixtures.py`:

- 3 items per source, descriptions PII-redacted and truncated to 300 characters (we never commit full vacancy texts);
- logos removed.

Hand edits, so every source has at least one item that passes the relevance filter:

- `arbeitnow/page1.json`: item 1 title set to "Data Engineer (m/w/d)", tags to ["Data", "Python"];
- `remoteok/api.json`: item 1 position set to "Senior Data Engineer", location to "Europe".

Element 0 of `remoteok/api.json` is Remote OK's legal notice, kept on purpose.
