# MCP server

`jobpulse` exposes the job-market data as [Model Context Protocol](https://modelcontextprotocol.io)
tools, so any MCP client (desktop chat, IDE, agent) can query it. Code:
`src/jobpulse/mcp_server/server.py` (official Python SDK 2.x, `MCPServer`, stdio transport).

## Tools (all read-only)

| Tool | Arguments | Returns |
|---|---|---|
| `search_vacancies` | `query`, `region` (ALL/UA/EU_REMOTE/OTHER), `seniority`, `limit` ≤ 20 | One hit per vacancy: title, company, source, URL, date, ≤300-char snippet |
| `skill_trends` | `region`, `top` ≤ 30, `skill` | Top skills over the last 4 weeks, change in pp, weekly series; with `skill` also the skills that most often appear with it |
| `salary_stats` | `seniority`, `skill` | USD/month p25 / median / p75; groups with n < 5 are never returned |
| `ask_job_market` | `question`, `region`, `seniority` | Answer with `[n]` citations → vacancy URLs, the aggregate used, `grounded` flag |

The tools share `jobpulse.serving.queries` with the REST API (ADR 0008) and connect as the
read-only `jobpulse_api` role when `API_DATABASE_URL` is set.

## Run

```bash
make up            # Postgres (and migrations: creates the jobpulse_api role)
make mcp           # stdio server; normally the client starts it for you
```

The first `search_vacancies` / `ask_job_market` call loads bge-m3 (~2.3 GB, a few seconds);
`skill_trends` and `salary_stats` need no model.

## Connect a client

Most MCP clients read a JSON config with an `mcpServers` section. Add this, replacing the path
with your checkout, and restart the client:

```json
{
  "mcpServers": {
    "jobpulse": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/jobpulse", "python", "-m", "jobpulse.mcp_server.server"],
      "env": {"LOG_LEVEL": "WARNING"}
    }
  }
}
```

Settings (database URL, embedder) come from the repository's `.env`.

## Verified

- `tests/integration/test_mcp.py`: the SDK's in-process client lists the four tools (all
  annotated read-only), checks the 20-item cap, attribution fields, n ≥ 5 salary cells and
  citations, against the fixture database.
- Manual stdio check against the dev database (2026-12-20): the client started the server with
  `uv run python -m jobpulse.mcp_server.server`, listed the four tools and called `skill_trends`
  (region UA, week ending 2026-12-14: SQL 60, Python 59, ETL/ELT 46 vacancies over 4 weeks).
- Screenshot of a desktop client using the tools: TBD.
