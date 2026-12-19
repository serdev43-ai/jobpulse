# Evaluation

Real numbers only. Anything not measured yet is marked TBD.

## Extraction accuracy (50 hand-labelled vacancies)

Golden set: `evaluation/golden/extraction_labels.jsonl` — a stratified sample (source × language × has-salary) of canonical vacancies, labelled by hand with `make label` (every item confirmed by a human; model suggestions are only defaults). Metrics: per-field accuracy, salary exact / within ±10%, skills micro precision / recall / F1 after taxonomy normalisation. Produced by `make eval-extraction`.

<!-- EXTRACTION:START -->
TBD — no confirmed human labels yet (`make label`).
<!-- EXTRACTION:END -->

Baselines to compare: `rules-baseline | rules_v1` (keyword rules, no LLM) vs local LLMs (`qwen2.5:7b-instruct`, `llama3.1:8b`) on `extract_v1`.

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
_2026-12-19 · dataset `dev` · 28 questions · embeddings `BAAI/bge-m3@5617a9f61b:onnx` · chunker `sections_v1` · draft, rule-based labels — not yet verified by the owner_

| mode | hit@5 | recall@10 | MRR@10 |
|---|---|---|---|
| fulltext | 0.821 | 0.618 | 0.715 |
| vector | 0.929 | 0.491 | 0.841 |
| hybrid | 0.929 | 0.635 | 0.861 |

| lang | n | fulltext recall@10 | vector recall@10 | hybrid recall@10 |
|---|---|---|---|---|
| en | 12 | 0.450 | 0.516 | 0.526 |
| ru | 8 | 0.833 | 0.447 | 0.817 |
| uk | 8 | 0.654 | 0.499 | 0.617 |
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

- Overall, hybrid is best or tied on every metric on both sets (dev: hit@5 tied with vector at
  0.929; recall@10 0.635 vs 0.618 full text; MRR 0.861 vs 0.841 vector). It keeps vector
  search's early precision and most of full text's coverage of exact tool names.
- Vector search has the better early ranks (MRR) but lower recall@10: rarer exact terms
  ("Looker", "Flink") are not always in its top 10.
- Not a clean win everywhere: on the dev set full text beats hybrid on recall@10 for Russian
  (0.833 vs 0.817) and Ukrainian (0.654 vs 0.617) questions. Those questions name a tool in Latin
  script, which the keyword rules then match literally — the label bias above works in full
  text's favour exactly there.
- Not measured yet (TBD): the `english` text-search config for English rows; multilingual-e5
  vs bge-m3 (ADR 0007); ef_search / k sensitivity.

## RAG answers

- Citation post-check on every answer (`citation_check` in the output): invalid `[n]` / `[S1]`
  are stripped and reported; `grounded` = no invalid and at least one valid citation.
- LLM-judged metrics (faithfulness, answer relevancy, context precision / recall): **TBD** — no
  LLM is running locally yet and no judge key is configured; the CI step prints "skipped".
- Current answerer without an LLM: `extractive_v1` (template over `[S1]` + best-matching
  sentences), labelled as such.
