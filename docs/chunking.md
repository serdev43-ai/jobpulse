# Chunking

Code: `src/jobpulse/embeddings/chunking.py` · version constant `CHUNKER_VERSION = "sections_v1"`
(stored on every `core.chunks` row; a new version re-chunks everything and old chunks are deleted).

## What a vacancy becomes

1. **Section chunks.** `description_clean` (already PII-redacted) is split at detected headings —
   Requirements / Responsibilities / Nice to have / We offer / About — in English, Ukrainian,
   Russian and German variants (`SECTION_HEADINGS`). A line is a heading only if it is short
   (≤ 6 words, ≤ 60 chars, no trailing period) and starts with a known variant, so a sentence like
   "Requirements are discussed with the client…" stays body text.
   - Sections under ~60 tokens are merged into their neighbour (`intro+requirements`), so we do
     not embed three-word fragments.
   - Sections over ~350 tokens are split at sentence / line boundaries, repeating ~50 tokens of
     whole sentences at the start of the next piece (overlap keeps a requirement that straddles
     the cut retrievable from both sides).
2. **One card chunk** per vacancy: role, normalised skills, seniority, remote policy and salary
   from the *current* extraction (dbt `fct_vacancy` + `int_vacancy_skills`). Prose rarely says
   "skills: Airflow, dbt" in one place; the card does, which helps skill-centric questions.
3. **Header line on every chunk:** `<title> | <company> | <region> | <seniority> | <date>`.
   A chunk cut out of its vacancy still says what it belongs to — for the embedder, for full-text
   ranking (the header gets tsvector weight A) and for the answer prompt.

Sizes are in characters, converted with 4 chars ≈ 1 bge-m3 token. Measured on our data with the
bge-m3 tokenizer: median 4.5 chars/token for English, 4.6 German, 3.9 Ukrainian — so the 1400-char
cap stays under ~360 tokens in every language, far below bge-m3's 8192-token limit and inside
the 512 tokens the embedder truncates to.

On the dev snapshot (2026-12-19): 113 canonical vacancies → 630 chunks (517 section, 113 card);
section chunks average 911 chars. Section labels found: intro 173, responsibilities 103,
nice_to_have 70, requirements 64, offer 48, about 40, merged ones 15.

## IDs and idempotency

- `chunk_id = sha256(vacancy_id, chunker_version, chunk_index)` — stable across reruns.
- `chunk_hash = sha256(title_line, text)` — the embedding cache key together with the model id
  (`core.embedding_cache`). A chunk whose text did not change keeps its vector; a re-posted
  vacancy with the same text costs no embedding at all.
- The index mirrors canonical, non-archived vacancies: chunks of duplicates / archived rows are
  deleted on the next run.

## Alternatives considered

| Option | Why not (here) |
|---|---|
| Whole document, one vector | Vacancies run 3–7k chars (p90 ≈ 7k); one vector blurs "requirements" with "about the company", and long ones exceed a useful context slice for the answer prompt. |
| Fixed-size windows (e.g. 512 tokens, 64 overlap) | Simple, but cuts mid-list and mixes sections; headings are cheap to detect in job ads, so we get semantic units for free. |
| Semantic chunking (split where adjacent-sentence embeddings diverge) | Needs an embedding pass per sentence before chunking (cost ×N on CPU) and is hard to make deterministic across model versions; the gain over explicit headings on structured job ads is unproven. |
| Sentence-level chunks | Too small for context; retrieval returns fragments without the surrounding requirement list. |

Known limits: headings written as inline bold text without a line break are not detected (the
section stays in `intro`); a vacancy with no headings becomes size-based pieces of one `intro`
section. Both still get the header line and the card.
