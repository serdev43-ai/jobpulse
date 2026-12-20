# jobpulse frontend

React 19 + TypeScript + Vite. TanStack Query for data, Recharts for charts. The API client is
typed from the committed `../openapi.json` (`npm run gen:api`; CI fails if it is stale).

| Page     | Shows                                                                                     | API                 |
| -------- | ----------------------------------------------------------------------------------------- | ------------------- |
| Trends   | top skills (4 weeks), weekly share of one skill, skills asked together, junior / AI share | `/trends/*`         |
| Salaries | p25 / median / p75 in USD per month, groups with n ≥ 5                                    | `/salaries`         |
| Search   | hybrid search, one result per vacancy, link to the original posting                       | `/vacancies/search` |
| Ask      | answer streamed over SSE with `[n]` citations                                             | `/ask/stream`       |

```bash
make api            # backend on :8010
make frontend-dev   # http://127.0.0.1:5173
make frontend-check # API types, tsc, eslint, prettier, vitest, build
```

Node ≥ 24 (`.nvmrc`: 26). `VITE_API_URL` overrides the backend URL.

## Static demo

`VITE_DEMO=1` (`npm run build:demo`) builds a backend-free version that reads
`public/demo/*.json`, written by the `serving/demo_export` Dagster asset or
`make demo-export`. Trends and Salaries show the full snapshot; Search and Ask offer only the
recorded example queries, and a banner says so. This is what the Pages workflow publishes.
