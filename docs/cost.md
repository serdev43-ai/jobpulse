# Cost, tokens and latency

Budget: **$0**. Everything runs on one laptop (Apple Silicon, CPU only for embeddings) in Docker
Compose; no paid service is used. Numbers below were measured on 2026-12-20 on the dev database
(113 canonical vacancies, 630 chunks) unless marked otherwise.

## The default pipeline (no LLM)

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

Measured on 2026-12-23 with `qwen2.5:7b-instruct` (Q4, 4.7 GB) in native Ollama on an M4 Pro, one
request at a time, from `core.llm_calls`:

| | `extract_v1` | `extract_v2` |
|---|---|---|
| calls / invalid answers / repair turns | 150 / 0 / 0 | 50 / 0 / 0 |
| latency mean / median / p95 | 12.9 s / 12.1 s / 22.8 s | 13.9 s / 13.1 s / 21.7 s |
| input tokens, mean / median | 1,961 / 1,860 | 2,387 / 2,319 |
| output tokens, mean / max | 407 / 988 | 428 / 839 |

The laptop was also running other projects' containers, so read the latency as "a busy laptop".
Loaded with an 8k context the model takes 5.0 GB of unified memory. Rules need 18.8 ms for the same
vacancy, about 700 times less. The output is twice the 150-250 tokens assumed before measuring,
mostly the `evidence` quotes. Of each call, 1,207 tokens (XLM-RoBERTa count, a proxy) are the fixed
system prompt with its two examples.

### Projected cost on a paid API (estimate, not a bill)

```
cost per run ≈ N_vacancies × (input_tokens × price_in + output_tokens × price_out) / 1,000,000
             × (1 + repair_rate)                         # a repair turn resends the conversation
```

With the measured means (1,961 input and 407 output tokens, no repair turns) and the observed
cache behaviour (only new or changed texts are sent), the daily volume of this project — median
3 new canonical vacancies a day, interquartile range 1–6, over the last 30 days (21 days with
data) — is about 2k–12k input and 0.4k–2.4k output tokens a day.
List prices change often and were not verified for this document: put the current per-million
prices into `LLM_PRICE_INPUT_PER_MTOK` / `LLM_PRICE_OUTPUT_PER_MTOK` and `core.llm_calls.est_cost_usd`
is filled per call; `mart_extraction_quality` sums it. No dollar figure is given here on purpose.

Levers if it ever costs money: the 1,207-token fixed part is 60% of a median call (prompt caching
on providers that support it, or fewer few-shot examples); the cache already prevents re-sending
unchanged texts; the rules baseline handles salary and seniority well enough to skip those fields.

## Observability cost

- `core.llm_calls`: one row per call, 0.5 MB so far — always on, free.
- Langfuse Cloud Hobby: free tier, needs an account (owner action, see README). Status: not set up.
- Self-hosted Langfuse (`make obs-up`): 6 containers with memory limits adding up to ~2.9 GB
  (worker 640 MB, web 768 MB, ClickHouse 900 MB, MinIO 256 MB, Redis 128 MB, Postgres 192 MB) and
  ~3 GB of images. Real usage was not measured (`make obs-stats`): not started on this machine because
  the Docker VM (7.65 GB) had ~1.75 GB free next to another project's containers.

## Free tiers for the public parts

All checked on 2026-12-21 on the vendors' pages; none needs a card.

| Service | Used for | Free limits that matter here | Source |
|---|---|---|---|
| GitHub Actions | CI, eval gate, Terraform validate, Pages build | Standard GitHub-hosted runners are free for public repositories | docs.github.com, "About billing for GitHub Actions" |
| GitHub Pages | Static demo (~140 KB of JSON + the built UI) | Site ≤ 1 GB, soft 100 GB bandwidth / month | docs.github.com, "GitHub Pages limits" |
| Neon Free | Optional demo database (`make demo-publish`) | 1 GB storage per project, 100 CU-hours / project / month, scale to zero after 5 min, 6 h history window; compute is suspended (data kept) when a limit is hit | neon.com/pricing (page dated 2026-12-14) |
| Langfuse Cloud Hobby | Optional tracing | 50k units / month, 30 days of data access, 2 users | langfuse.com/pricing |

In use: GitHub Actions and Pages. Optional and not set up: Neon, Langfuse Cloud.
Monthly cost of the project as built: **$0**.

## At 100x

Projected from the measurements above (details and assumptions: [scaling_100x.md](scaling_100x.md)):

```
new canonical vacancies / day      ≈ 300
embedding CPU / day                ≈ 300 × 5.6 chunks × 0.144 s ≈ 4 min
rules extraction / day             ≈ 300 × 18.8 ms ≈ 6 s
LLM tokens / day                   ≈ 300 × 1,961 ≈ 0.6M in, 300 × 407 ≈ 0.12M out
local LLM time / day               ≈ 300 × 12.9 s ≈ 65 min (one request at a time)
LLM cost / month on a paid API     ≈ 18M × price_in / 1M + 3.7M × price_out / 1M
database size                      ≈ 1.5–3 GB (one Postgres, still laptop-sized)
```

Everything except a hosted LLM stays inside free tiers or on one machine. With a local model the
cost stays $0 and one laptop still keeps up: about an hour of extraction a day.
