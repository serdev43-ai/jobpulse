# Evaluation

Real numbers only. Anything not measured yet is marked TBD.

## Extraction accuracy (50 labelled vacancies)

Golden set: `evaluation/golden/extraction_labels.jsonl` — a stratified sample (source × language × has-salary) of canonical vacancies. **Who labelled:** all 50 items currently carry `labeled_by: "assistant"`: an AI model, not a person, read each redacted text and filled every field without looking at extractor output. That is a real annotation, but a single annotator who also wrote the extractor rules, so treat the numbers as indicative until the owner reviews them with `make label` (each reviewed item becomes `labeled_by: "human"`; the report counts both). Metrics: per-field accuracy, salary exact / within ±10%, skills micro precision / recall / F1 after taxonomy normalisation. Produced by `make eval-extraction`.

<!-- EXTRACTION:START -->
| model \| prompt | n | seniority | english_level | remote_policy | domain | salary_currency | salary exact | salary ±10% | skills P | skills R | skills F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| rules-baseline \| rules_v1 | 50 | 96% | 82% | 82% | 24% | 80% | 80% | 80% | 87% | 80% | 83% |
| rules-baseline \| rules_v2 | 50 | 96% | 88% | 82% | 34% | 98% | 98% | 98% | 87% | 80% | 83% |

Labelled vacancies: 50 (assistant: 50). Generated 2026-12-20T08:49:40+00:00.
Assistant labels were written by an AI model from the redacted text, without looking at extractor output; they are not yet reviewed by the owner.
<!-- EXTRACTION:END -->

Baselines to compare: `rules-baseline | rules_v1` (keyword rules, no LLM) vs local LLMs (`qwen2.5:7b-instruct`, `llama3.1:8b`) on `extract_v1`. LLM rows: **TBD** (the project runs without an LLM so far; `make bakeoff` once Ollama is set up).

### Prompt change v1 → v2 (drill g on real data)

`extract_v2` adds five instructions to the prompt: prefer the board's "Listed salary", ignore
money that is not pay (valuations, funding), map English wording without a CEFR level,
infer onsite from a city-only location, and domain conventions (iGaming → other, public sector →
govtech, benefits are not a domain). The rules baseline mirrors it as `rules_v2`, except the
onsite rule: a regex cannot tell a city from a country (Himalayas lists eligible countries), and
trying it lowered remote_policy from 82% to 76%, so it was dropped.

Measured on the same 50 labels (table above): salary 80% → 98%, domain 24% → 34%,
english 82% → 88%, the rest unchanged. **Caveat:** v2 was written after reading v1's mistakes on
these very 50 items, so the gain is optimistic; a held-out set is needed before promoting it.
v2 is therefore *not* the default: `EXTRACT_PROMPT` stays `extract_v1`, and both versions' rows
are kept side by side (`core.extractions` has 123 rows for each). To switch the marts:
`DBT_CURRENT_PROMPT_VERSION=rules_v2 make dbt-build`.

## Retrieval (fulltext vs vector vs hybrid)

**Golden set** `evaluation/golden/rag_golden.jsonl`: 28 questions (12 en, 8 uk, 8 ru), 9 of them
with a region filter. Each has a transparent relevance rule (regex over title or title + text,
optional region); `relevant_vacancy_ids` are what the rule matched in the dev data on the draft
date (`make rag-golden`). Status: **drafted by the assistant, not yet verified by the owner**
(`verified_by_owner: false` on every row). Reference outlines say what a good answer lists.

**Bias, stated up front.** Keyword rules define relevance by literal terms, which flatters full
text and under-credits vector search for paraphrases the rule does not know (a vacancy about
"streaming pipelines" without the word "Kafka" counts as irrelevant). Questions are paraphrased
and multilingual to soften this. Treat the numbers as a regression baseline, not as absolute
quality — they become stronger evidence once the owner verifies or edits the labels.

**Metrics** per question over the top 10 *distinct vacancies* (one chunk per vacancy):
hit@5 (any relevant in top 5), recall@10 (share of relevant found; with more than 10 relevant the
maximum is below 1), MRR@10. Mean over questions. `make eval-retrieval` (dev) /
`retrieval_eval --fixture` (CI).

### Dev data (bge-m3, all canonical vacancies)

<!-- RETRIEVAL:DEV:START -->
_2026-12-20 · dataset `dev` · 28 questions · embeddings `BAAI/bge-m3@5617a9f61b:onnx` · chunker `sections_v1` · rule-based draft labels, not yet verified by the owner; 7 reviewed and corrected by the assistant_

| mode | hit@5 | recall@10 | MRR@10 |
|---|---|---|---|
| fulltext | 0.821 | 0.615 | 0.715 |
| vector | 0.893 | 0.484 | 0.806 |
| hybrid | 0.929 | 0.627 | 0.861 |

| lang | n | fulltext recall@10 | vector recall@10 | hybrid recall@10 |
|---|---|---|---|---|
| en | 12 | 0.454 | 0.508 | 0.517 |
| ru | 8 | 0.826 | 0.447 | 0.810 |
| uk | 8 | 0.646 | 0.483 | 0.609 |
<!-- RETRIEVAL:DEV:END -->

### CI fixture (gate)

60 vacancies (40 picked as relevant to 10 golden questions, 20 random distractors), each indexed
from a ≤ 300-char snippet + card, bge-m3 vectors precomputed (`evaluation/fixtures/rag/`).
Relevance is re-derived on the fixture text with the same rules. Thresholds in
`evaluation/thresholds.yaml` = values measured on 2026-12-19 minus 0.05; the Eval workflow fails
below them.

<!-- RETRIEVAL:FIXTURE:START -->
_2026-12-19 · dataset `fixture` · 10 questions · embeddings `BAAI/bge-m3@5617a9f61b:onnx` · chunker `sections_v1` · draft, rule-based labels — not yet verified by the owner_

| mode | hit@5 | recall@10 | MRR@10 |
|---|---|---|---|
| fulltext | 0.900 | 0.865 | 0.850 |
| vector | 0.900 | 0.745 | 0.810 |
| hybrid | 1.000 | 0.930 | 0.925 |

| lang | n | fulltext recall@10 | vector recall@10 | hybrid recall@10 |
|---|---|---|---|---|
| en | 5 | 0.730 | 0.590 | 0.860 |
| ru | 3 | 1.000 | 0.889 | 1.000 |
| uk | 2 | 1.000 | 0.917 | 1.000 |
<!-- RETRIEVAL:FIXTURE:END -->

### Reading the numbers

- On these tool-name questions hybrid is best on every metric on both sets (dev: hit@5 0.929 vs
  0.893 vector; recall@10 0.627 vs 0.615 full text; MRR 0.861 vs 0.806 vector). It keeps vector
  search's early precision and most of full text's coverage of exact tool names. On
  meaning-level queries the picture flips (next section).
- Vector search has the better early ranks (MRR) but lower recall@10: rarer exact terms
  ("Looker", "Flink") are not always in its top 10.
- Not a clean win everywhere: on the dev set full text beats hybrid on recall@10 for Russian
  (0.826 vs 0.810) and Ukrainian (0.646 vs 0.609) questions. Those questions name a tool in Latin
  script, which the keyword rules then match literally — the label bias above works in full
  text's favour exactly there.
- Not measured yet (TBD): the `english` text-search config for English rows; ef_search / k
  sensitivity.

## Embedding model benchmark (bge-m3 vs multilingual-e5-large)

The golden set above was drafted from keyword rules, which favours full text. This benchmark
uses 20 different queries written as meanings, not tool names ("roles at medical device
companies", "вакансії в банках", "позиции для начинающих"), in `evaluation/golden/embed_benchmark.jsonl`.
Relevance: the assistant read every indexed vacancy (title, extracted card, description) and
listed the relevant ones per query (142 judgements, `labeled_by: "assistant"`; same caveat as
above). Run with `make embed-benchmark`.

<!-- EMBED_BENCHMARK:START -->
20 queries (7 en, 7 uk, 6 ru) over 113 vacancies / 630 chunks, exact cosine search, top 10 distinct vacancies.

| model | hit@5 | recall@10 | MRR@10 | recall@10 en | uk | ru | query embed, ms |
|---|---|---|---|---|---|---|---|
| BAAI/bge-m3@5617a9f61b:onnx | 0.900 | 0.534 | 0.777 | 0.522 | 0.553 | 0.526 | 15.7 |
| intfloat/multilingual-e5-large@3d7cfbdacd:onnx | 0.950 | 0.444 | 0.760 | 0.466 | 0.372 | 0.501 | 22.8 |

Same 20 queries through the live index (bge-m3), by retrieval mode:

| mode | hit@5 | recall@10 | MRR@10 |
|---|---|---|---|
| fulltext | 0.650 | 0.235 | 0.501 |
| vector | 0.900 | 0.534 | 0.777 |
| hybrid | 0.900 | 0.471 | 0.773 |

Generated 2026-12-20T08:34:48+00:00.
<!-- EMBED_BENCHMARK:END -->

Reading it:

- bge-m3 wins on recall@10 (0.534 vs 0.444), mostly on Ukrainian queries (0.553 vs 0.372);
  e5 finds a first relevant hit in the top 5 slightly more often (0.95 vs 0.90). Recall over
  10 results is what the RAG context needs, so bge-m3 stays the default (ADR 0007).
- On meaning-level queries **hybrid is worse than vector alone** (recall@10 0.471 vs 0.534):
  full text finds little here (0.235) and RRF lets its weak hits take slots in the top 10. On the
  tool-name golden set the opposite holds. The honest summary: hybrid protects exact-term
  queries, vector alone is better for paraphrases; a query-type router or a weighted fusion is
  the next experiment, not done yet.
- Query embedding latency on this laptop CPU: ~16 ms (bge-m3) vs ~23 ms (e5) per query.

## RAG answers

- Citation post-check on every answer (`citation_check` in the output): invalid `[n]` / `[S1]`
  are stripped and reported; `grounded` = no invalid and at least one valid citation.
- LLM-judged metrics (faithfulness, answer relevancy, context precision / recall): **TBD** — no
  LLM is running locally yet and no judge key is configured; the CI step prints "skipped".
- Current answerer without an LLM: `extractive_v1` (template over `[S1]` + best-matching
  sentences), labelled as such.
