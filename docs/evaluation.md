# Evaluation

Real numbers only. Anything not measured yet is marked TBD.

## Extraction accuracy (50 hand-labelled vacancies)

Golden set: `evaluation/golden/extraction_labels.jsonl` — a stratified sample (source × language × has-salary) of canonical vacancies, labelled by hand with `make label` (every item confirmed by a human; model suggestions are only defaults). Metrics: per-field accuracy, salary exact / within ±10%, skills micro precision / recall / F1 after taxonomy normalisation. Produced by `make eval-extraction`.

<!-- EXTRACTION:START -->
TBD — no confirmed human labels yet (`make label`).
<!-- EXTRACTION:END -->

Baselines to compare: `rules-baseline | rules_v1` (keyword rules, no LLM) vs local LLMs (`qwen2.5:7b-instruct`, `llama3.1:8b`) on `extract_v1`.

## Retrieval and RAG

TBD (Phase 6).
