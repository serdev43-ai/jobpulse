# Evaluation

Real numbers only. Anything not measured yet is marked TBD.

## Extraction accuracy (50 labelled vacancies)

Golden set: `evaluation/golden/extraction_labels.jsonl` — a stratified sample (source × language × has-salary) of canonical vacancies. **Who labelled:** all 50 items currently carry `labeled_by: "assistant"`: an AI model, not a person, read each redacted text and filled every field without looking at extractor output. That is a real annotation, but a single annotator who also wrote the extractor rules, so treat the numbers as indicative until the owner reviews them with `make label` (each reviewed item becomes `labeled_by: "human"`; the report counts both). Metrics: per-field accuracy, salary exact / within ±10%, skills micro precision / recall / F1 after taxonomy normalisation. Produced by `make eval-extraction`.

<!-- EXTRACTION:START -->
| model \| prompt | n | seniority | english_level | remote_policy | domain | salary_currency | salary exact | salary ±10% | skills P | skills R | skills F1 | taxonomy skills P / R / F1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:7b-instruct \| extract_v1@0ff6213e9e | 49 | 69% | 69% | 78% | 57% | 92% | 92% | 92% | 61% | 69% | 65% | 93% / 70% / 80% |
| qwen2.5:7b-instruct \| extract_v2@a0aee2499b | 49 | 71% | 71% | 80% | 65% | 96% | 96% | 96% | 62% | 70% | 66% | 94% / 71% / 81% |
| rules-baseline \| rules_v1 | 50 | 96% | 82% | 82% | 24% | 80% | 80% | 80% | 87% | 80% | 83% | 87% / 91% / 89% |
| rules-baseline \| rules_v2 | 50 | 96% | 88% | 82% | 34% | 98% | 98% | 98% | 87% | 80% | 83% | 87% / 91% / 89% |

Evidence quotes found word for word in the vacancy, qwen2.5:7b-instruct | extract_v1@0ff6213e9e: 658 of 722 (91%).

Evidence quotes found word for word in the vacancy, qwen2.5:7b-instruct | extract_v2@a0aee2499b: 209 of 233 (90%).

Labelled vacancies: 50 (assistant: 50). Generated 2026-12-23T11:54:47+00:00.
Assistant labels were written by an AI model from the redacted text, without looking at extractor output; they are not yet reviewed by the owner.
<!-- EXTRACTION:END -->

### Rules or a local LLM?

`qwen2.5:7b-instruct` (Q4, Ollama, temperature 0) ran on 2026-12-23 over all 147 canonical
vacancies with `extract_v1` and over the labelled ones with `extract_v2`. One labelled text has
changed since labelling, so the LLM rows have n = 49.

- **Format is solved, accuracy is not.** All 200 completed calls returned schema-valid JSON on the
  first attempt (structured outputs plus Pydantic); no repair turn was needed.
- **The LLM is better at meaning:** business domain 57-65% vs 24-34% for keywords, and salary with
  the plain v1 prompt (92% vs 80%).
- **The rules are better at conventions:** seniority 96% vs 69-71%, English level 82-88% vs 69-71%.
  The usual LLM error is guessing where the text gives no level ("3+ years of experience" →
  senior, "English is a must" → fluent) although the prompt says to answer "unknown".
- **Evidence quotes catch made-up support:** 91% of the quotes the model gives (658 of 722, v1) are
  word for word in the vacancy. Most misses are skill lists stitched from several sentences; one
  "Fluent English" quote was copied from the prompt's own example, not from the vacancy.
- **Skills:** the strict score punishes the LLM for free phrases ("CI/CD pipelines", "ETL/ELT
  processes") that the taxonomy does not know. On taxonomy skills, the only ones that reach the
  marts, it is more precise (93-94% vs 87%) but misses more (recall 70-71% vs 91%).
- **Decision:** rules stay the default for the marts (ADR 0004). The obvious next step is per-field
  routing, domain from the LLM and the rest from rules; it needs a held-out set first.
- **Bias to keep in mind:** the assistant wrote both the rules and the labels, which favours the
  rules on ambiguous cases.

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

`make eval-answers` sends every question through the production `ask()` path and scores the
answers with deterministic checks (definitions in `src/jobpulse/evaluation/answer_eval.py`):

- *answered*: not refused, among questions whose retrieved context holds a relevant vacancy;
- *grounded*: at least one valid citation and no invented `[n]` (these are stripped and counted);
- *sentences cited*, *cited relevant*;
- *right company*: a list line that names a company cites a vacancy of that company;
- *statistics right*: questions with an `[S1]` block that were not refused and quote no wrong
  percentage (an answer without any percentage passes);
- *same language*: a script-level check.

Three question sets: `golden` (used while writing `answer_v2`), `heldout` (not looked at while
writing it) and `stats` (10 questions the marts answer, added after the finding below).

<!-- ANSWERS:START -->
| questions | answerer | answered | grounded | invented [n] | sentences cited | cited relevant | right company | statistics right | same language | median latency |
|---|---|---|---|---|---|---|---|---|---|---|
| golden (28) | extractive_v1 | 100% of 27 | 100% | 0 | 100% | 63% | 100% of 104 | 2 of 2 | 96% | 0.0 s |
| golden (28) | qwen2.5:7b-instruct, answer_v1@071218c83b | 44% of 27 | 62% | 1 | 35% | 73% | 100% of 14 | 1 of 2 | 38% | 6.0 s |
| golden (28) | qwen2.5:7b-instruct, answer_v2@4e1c156f52 | 85% of 27 | 100% | 0 | 97% | 85% | 100% of 39 | 1 of 2 | 87% | 8.9 s |
| heldout (20) | extractive_v1 | 100% of 18 | 100% | 0 | 100% | 36% | 100% of 69 | 0 of 0 | 75% | 0.0 s |
| heldout (20) | qwen2.5:7b-instruct, answer_v1@071218c83b | 56% of 18 | 82% | 0 | 58% | 36% | 71% of 7 | 0 of 0 | 45% | 9.4 s |
| heldout (20) | qwen2.5:7b-instruct, answer_v2@4e1c156f52 | 78% of 18 | 100% | 0 | 100% | 70% | 100% of 20 | 0 of 0 | 71% | 8.8 s |
| stats (10) | extractive_v1 | n/a of 0 | 100% | 0 | 100% | n/a | 100% of 39 | 10 of 10 | 90% | 0.0 s |
| stats (10) | qwen2.5:7b-instruct, answer_v1@071218c83b | n/a of 0 | 100% | 0 | 93% | n/a | n/a of 0 | 9 of 10 | 40% | 9.2 s |
| stats (10) | qwen2.5:7b-instruct, answer_v2@4e1c156f52 | n/a of 0 | 100% | 0 | 85% | n/a | 100% of 12 | 5 of 10 | 100% | 10.5 s |

147 vacancies indexed. Generated 2026-12-23T12:57:12+00:00.
<!-- ANSWERS:END -->

**What it shows**

- `answer_v1` was not usable with a 7B model: it refused more than half of the answerable golden
  questions and answered most of the others in the wrong language. Naming the language and the
  refusal condition in code (`answer_v2`) raised answered from 44% to 85%, and on the held-out set
  from 56% to 78%. The held-out gain is smaller, as expected; it is the number to trust.
- **The old number check missed a real error.** "Numbers in context" was 100% for the model, yet a
  demo answer said "Python (64%)": 64 was the count, the share was 80%. The number was in the
  context, only its meaning was wrong. On the 10 statistics questions `answer_v2` got 5 right: four
  mixed up counts and shares and one was refused. `answer_v1` scores 9 mostly because it rarely
  quotes a percentage.
- So `ask()` now checks percentages against `[S1]` and replaces a wrong or refused answer with the
  deterministic template. The table scores the model **without** that guard.
- The template (`extractive_v1`) never misquotes, but it cites off-topic examples more often
  (cited relevant 36% held-out vs 70% for the model). Public demo answers use the template.
- `cited relevant` on the held-out set is a lower bound: its ids were judged on an older snapshot.

**What it does not show.** No check here proves that a cited sentence says what its source says.
One exported answer listed a vacancy of one company under another company's name; that is why
*right company* exists, and it covers only that kind of error. There is no LLM judge on purpose: a
7B model grading its own answers is weak evidence, and a stronger one is a paid API.
