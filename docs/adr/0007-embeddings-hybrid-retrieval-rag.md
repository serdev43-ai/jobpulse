# ADR 0007 — bge-m3 embeddings, pgvector HNSW, hybrid retrieval with RRF, grounded RAG

- Status: accepted (embedding benchmark done 2026-12-20, see Alternatives)
- Date: 2026-12-19

## Context

Phase 6 needs multilingual (uk / ru / en / de) semantic search over vacancies and answers that
cite their sources, on a laptop CPU, $0, inside the existing Postgres (ADR 0002). No LLM is
running locally yet (owner's decision for now), so the answer step must also work without one.

## Decision

**Embeddings — `BAAI/bge-m3`, dense 1024-d, via its official ONNX export on CPU.**
- Multilingual by training (100+ languages incl. Ukrainian), 8192-token context, MIT licence,
  no query/passage prefixes. Vectors are the normalised [CLS] embedding — verified equal (cos 1.0)
  to the model's `sentence_embedding` output and batch-invariant.
- `onnxruntime` + `tokenizers` instead of `sentence-transformers`: a ~20 MB runtime instead of
  torch (hundreds of MB on Linux), same model weights. Revision pinned
  (`5617a9f61b…`); only `onnx/` is downloaded (~2.3 GB) into `EMBED_CACHE_DIR`, loaded offline
  afterwards. The Docker services mount that folder read-only.
- `embed_model_id = BAAI/bge-m3@<rev>:onnx` is stored on every chunk and in the cache key.
- Cost on this Mac (CPU, all cores): 630 chunks in 2 min 48 s (~0.27 s / chunk); a short query ≈ 14 ms (median of 9)
  after a ~2.7 s model load.

**Storage — `core.chunks` with `vector(1024)` + HNSW (`m = 16, ef_construction = 64`,
`vector_cosine_ops`).**
- HNSW over IVFFlat: no training step (IVFFlat must see the data to pick lists and degrades as
  data drifts), better recall/latency trade-off, incremental inserts. Costs: slower builds and
  more memory — irrelevant at our size.
- `hnsw.ef_search` is set per query (`HNSW_EF_SEARCH`, default 80, always ≥ the candidate count,
  otherwise results are silently truncated). Filtered queries use pgvector's
  `hnsw.iterative_scan = relaxed_order` so a selective filter does not empty the result.
- At today's 630 chunks the planner picks an exact sequential scan (cheaper and exact); the index
  plan and timings are in `docs/sql/explain_vector.md`.

**Full text — `tsvector('simple', immutable_unaccent(…))`, title line weight A, text weight B, GIN.**
- Postgres has no Ukrainian stemmer; `simple` + unaccent is the honest multilingual baseline.
  `unaccent()` is only STABLE, so a wrapper pinning the function and dictionary
  (`core.immutable_unaccent`) is declared IMMUTABLE for the generated column (verified: `Über café`
  → `uber cafe`).
- Questions are turned into an OR query over non-stop-word terms (not `websearch_to_tsquery`'s
  implicit AND, which matches almost nothing for a natural-language question) and ranked with
  `ts_rank_cd`. Whether an extra `english` config helps English rows: TBD (not measured).

**Fusion — Reciprocal Rank Fusion, k = 60, max 2 chunks per vacancy.**
- Ranks, not scores: `ts_rank_cd` and cosine are not on one scale; RRF needs no per-query weights.
- Implemented as one SQL statement (production: one round trip) and in Python (readable, unit
  tested); an integration test asserts identical ids, scores and per-retriever ranks with and
  without filters. Filters (region, seniority, remote policy, source, published_after) are
  applied inside each candidate query.

**Answers — numbered sources + a statistics block from the marts.**
- Top 8 chunks become sources `[1]..[n]` (title, company, region, date, URL, ≤ 900 chars). For
  aggregate questions ("which skills…", "how many…", "most in demand…" in en/uk/ru) the question's
  region / seniority are detected and the marts are queried for the last 28 days: matching
  vacancy count and top skills with shares, cited as `[S1]` with tables and window. Retrieval
  cannot count; the marts can. Small samples (< 20) are flagged, and a region-wide baseline is
  added when the seniority slice is small.
- Prompt `answer_v2` (versioned by content hash): answer only from context, cite every line,
  counts only from `[S1]`. The answer language and the exact "not enough data" sentence are filled
  in by code. `answer_v1` left both to the model; the 7B model then refused about half the
  answerable questions and often drifted to another language (docs/evaluation.md).
- Post-check: citations that point at nothing are stripped and reported; `grounded = no invalid
  citations and at least one valid one`.
- Without an LLM (`LLM_PROVIDER` not ollama/gemini) the answerer is `extractive_v1`: a template
  stating the `[S1]` numbers plus the best-matching sentence of each source. It is labelled as
  such in the output and in `core.llm_calls`; it is never presented as a model answer.
- Statistics guard: when the marts answer the question and the model refuses, or quotes a
  percentage the `[S1]` block does not hold, its text is dropped for that template and the reason
  is returned in `citation_check.fallback`. Found on a real answer: "Python (64%)", where 64 was
  the count and the share was 80%.
- Every query embedding and answer call is logged in `core.llm_calls` (purpose embed / answer).

## Consequences

- Retrieval works today on CPU with no running LLM; switching to Ollama changes only the answer
  step (`LLM_PROVIDER=ollama`).
- Evaluation (docs/evaluation.md) on draft, rule-based labels: hybrid ≥ each single retriever on
  hit@5 / recall@10 / MRR on both the dev set and the CI fixture. The labels flatter full text
  (keyword rules) and are not yet owner-verified.
- CI gets the real retrieval code with bge-m3 vectors precomputed for a 60-vacancy fixture
  (snippets ≤ 300 chars, ~350 KB), no model download.
- New model or chunker version = new `embed_model_id` / `chunker_version` → re-embed (cache by
  chunk hash keeps it incremental).

## Alternatives

- **multilingual-e5-large** (same size, needs `query:` / `passage:` prefixes, mean pooling):
  benchmarked on 20 meaning-level queries (7 en / 7 uk / 6 ru) over the same 630 chunks with
  exact cosine search. recall@10: bge-m3 **0.534**, e5 **0.444** (uk 0.553 vs 0.372); hit@5
  0.90 vs 0.95; MRR@10 0.777 vs 0.760; query latency ~16 ms vs ~23 ms on the laptop CPU.
  bge-m3 stays. Relevance labels were written by the assistant (see docs/evaluation.md), so the
  gap is indicative; e5 vectors stay in `core.embedding_cache` for a blue/green switch.
- **Ollama embeddings (`bge-m3` via Ollama)**: would tie embeddings to the LLM server being up;
  ONNX in-process keeps indexing independent.
- **sentence-transformers / torch**: same vectors, much heavier image.
- **Separate vector DB (Qdrant, etc.)**: second store to sync and back up; pgvector keeps joins
  to marts and filters in one SQL statement (ADR 0002).
- **Weighted score fusion / learned reranker**: needs score calibration or a cross-encoder pass
  (CPU cost); revisit with verified labels.
- **LangChain / LlamaIndex**: the pipeline is ~300 lines of explicit code; a framework would hide
  the parts we want to show and test.
