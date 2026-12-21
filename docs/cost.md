# Cost, tokens and latency

Budget: **$0**. Everything runs on one laptop (Apple Silicon, CPU only for embeddings) in Docker
Compose; no paid service is used. Numbers below were measured on 2026-12-20 on the dev database
(113 canonical vacancies, 630 chunks) unless marked otherwise.

## What runs today (no LLM)

| Step | Measured | How |
|---|---|---|
| Extraction, rules baseline | **18.8 ms / vacancy** | `RulesExtractor.extract` over the 113 texts, one process |
| Embedding a chunk, bge-m3 ONNX, CPU | **144 ms / chunk** (batch of 128) | `embed()` after warm-up; 630 chunks ≈ 1.5 min |
| Embedding a query, bge-m3 | **15.7 ms** | embed benchmark (20 queries) |
| Embedding a query, multilingual-e5-large | 22.8 ms | same |
| Whole corpus with e5 (first run, incl. model load) | 1 min 58 s | embed benchmark |
| Postgres database | 48 MB | `pg_database_size`; chunks 13.7 MB, embedding cache 7.5 MB |

Rerun cost is close to zero by design: extraction is keyed by (vacancy, content hash, prompt
version, model) and embeddings by (chunk text hash, model). On the dev database `core.llm_calls`
holds 685 extraction cache hits against 244 real extraction calls; a rerun of extraction over
the 113 vacancies made **0 provider calls (113 cache hits)**, and a rerun of `make embed` after
the PII fix re-embedded 1 chunk out of 630 (3 cache hits, 4 changed).

## LLM extraction: tokens, seconds, projected cost

Local Ollama has not been run in this project yet (the owner chose "no LLM for now"), so seconds
per vacancy on Ollama and real output token counts are **TBD** — `make bakeoff` fills them once
Ollama is set up, and `mart_extraction_quality` then reports tokens and latency per
prompt/model from `core.llm_calls`.

What can be measured without an LLM is the size of the input:

| `extract_v1` prompt per vacancy (system + few-shot + vacancy) | tokens |
|---|---|
| median | 2,015 |
| p90 | 2,566 |
| max | 2,886 |
| total for 113 vacancies | 235,011 |
| of which the fixed system prompt + examples | 1,207 per call |

Counted with the XLM-RoBERTa tokenizer that ships with bge-m3 — a **proxy**: Llama, Qwen and
Gemini tokenizers differ by roughly ±20% on mixed Ukrainian/English text. Output is a short JSON
object; ~150–250 tokens is a reasonable expectation, but it is not measured.

### Projected cost on a paid API (estimate, not a bill)

```
cost per run ≈ N_vacancies × (input_tokens × price_in + output_tokens × price_out) / 1,000,000
             × (1 + repair_rate)                         # a repair turn resends the conversation
```

With the measured median input (2,015 tokens), an assumed 200 output tokens and the observed
cache behaviour (only new or changed texts are sent), the daily volume of this project — median
3 new canonical vacancies a day, interquartile range 1–6, over the last 30 days (21 days with
data) — is about 2k–12k input tokens a day.
List prices change often and were not verified for this document: put the current per-million
prices into `LLM_PRICE_INPUT_PER_MTOK` / `LLM_PRICE_OUTPUT_PER_MTOK` and `core.llm_calls.est_cost_usd`
is filled per call; `mart_extraction_quality` sums it. Until then the projected dollar figure is
**TBD**.

Levers if it ever costs money: the 1,207-token fixed part is 60% of a median call (prompt caching
on providers that support it, or fewer few-shot examples); the cache already prevents re-sending
unchanged texts; the rules baseline handles salary and seniority well enough to skip those fields.

## Observability cost

- `core.llm_calls`: one row per call, 0.5 MB so far — always on, free.
- Langfuse Cloud Hobby: free tier, needs an account (owner action, see README). Status: not set up.
- Self-hosted Langfuse (`make obs-up`): 6 containers with memory limits adding up to ~2.9 GB
  (worker 640 MB, web 768 MB, ClickHouse 900 MB, MinIO 256 MB, Redis 128 MB, Postgres 192 MB) and
  ~3 GB of images. Real usage via `make obs-stats`: **TBD** — not started on this machine because
  the Docker VM (7.65 GB) had ~1.75 GB free next to another project's containers.

## Free tiers for the public parts

All checked on 2026-12-21 on the vendors' pages; none needs a card.

| Service | Used for | Free limits that matter here | Source |
|---|---|---|---|
| GitHub Actions | CI, eval gate, Terraform validate, Pages build | Standard GitHub-hosted runners are free for public repositories | docs.github.com, "About billing for GitHub Actions" |
| GitHub Pages | Static demo (~140 KB of JSON + the built UI) | Site ≤ 1 GB, soft 100 GB bandwidth / month | docs.github.com, "GitHub Pages limits" |
| Neon Free | Optional demo database (`make demo-publish`) | 1 GB storage per project, 100 CU-hours / project / month, scale to zero after 5 min, 6 h history window; compute is suspended (data kept) when a limit is hit | neon.com/pricing (page dated 2026-12-14) |
| Langfuse Cloud Hobby | Optional tracing | 50k units / month, 30 days of data access, 2 users | langfuse.com/pricing |

Not set up yet (owner accounts needed): Neon, Langfuse Cloud, the GitHub repository and Pages.
Monthly cost of the project as built: **$0**.

## At 100x

Projected from the measurements above (details and assumptions: [scaling_100x.md](scaling_100x.md)):

```
new canonical vacancies / day      ≈ 300
embedding CPU / day                ≈ 300 × 5.6 chunks × 0.144 s ≈ 4 min
rules extraction / day             ≈ 300 × 18.8 ms ≈ 6 s
LLM input tokens / day             ≈ 300 × 2,015 ≈ 0.6M   (output: TBD, not measured)
LLM cost / month on a paid API     ≈ 30 × 0.6M × price_in / 1M + output   → TBD until prices are set
database size                      ≈ 1.5–3 GB (one Postgres, still laptop-sized)
```

Everything except a hosted LLM stays inside free tiers or on one machine. With a local model the
cost stays $0 and the limit becomes seconds per vacancy on the host (TBD until Ollama runs).
