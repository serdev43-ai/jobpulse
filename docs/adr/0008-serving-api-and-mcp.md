# 0008 — Serving: one query layer behind a REST API and an MCP server

Status: accepted (Phase 8)

## Context
The marts and the RAG pipeline need three consumers: a React UI, an MCP server for
desktop and IDE clients, and a static demo (GitHub Pages, no backend). Each would otherwise grow
its own SQL and drift. The API runs on a laptop next to the pipeline, so it must not be able to
read un-redacted `raw_*` tables or change data, and one person clicking "Ask" repeatedly must
not tie up the CPU embedder.

## Decision
- **Shared query layer** `jobpulse.serving.queries`: plain functions over a psycopg connection
  returning pydantic models. FastAPI uses the models as response schemas; MCP tools return
  their JSON; the demo export writes the same JSON to files.
- **FastAPI with sync endpoints** over a `psycopg_pool.ConnectionPool` (FastAPI runs them in a
  thread pool). The workload is short SQL plus a CPU-bound ONNX embedder, so async would add
  complexity without throughput. The embedder loads lazily on the first search.
- **Least privilege**: migration `0004` creates `jobpulse_reader` (NOLOGIN) with SELECT on
  `core.vacancies`, `core.chunks` and all `analytics` tables (plus default privileges, because
  dbt recreates tables), and INSERT on `core.llm_calls` only. `migrate` creates the login role
  `jobpulse_api` from `API_DB_PASSWORD`; the API connects with `API_DATABASE_URL`.
- **Rate limiting**: in-memory token bucket per client IP on `/ask` and `/ask/stream`
  (`API_ASK_PER_MINUTE`, `API_ASK_BURST`), 429 + `Retry-After`. One process, so no Redis.
- **SSE** for `/ask/stream`: `retrieval` → `token`… → `done`. The answerers return the whole
  text, so the stream is the finished answer in word-boundary pieces. That is documented in
  the code and here; true token streaming would need a streaming Ollama call.
- **Contract file**: `openapi.json` is committed and a test fails if it is stale; the frontend
  generates its TypeScript types from it.
- **Port 8010** by default (8000 is commonly taken by other local stacks).
- **MCP**: the official Python SDK 2.x. Its high-level server class is `MCPServer`
  (`mcp.server.mcpserver`), formerly `FastMCP` in 1.x; stdio transport.

## Consequences
- One place to change a query; API, MCP and demo stay consistent and are tested once.
- The API process cannot read raw feeds or extraction internals even if a query is wrong.
- The rate limiter resets on restart and is per process; enough for a local demo, not for a
  multi-instance deployment (see docs/scaling_100x.md).

## Alternatives
- Async SQLAlchemy / asyncpg: more moving parts for no measured gain at this size.
- GraphQL: one UI with fixed views does not need it.
- Rate limiting with slowapi + Redis: an extra service with no benefit for one process.
