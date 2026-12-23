# jobpulse — run `make help` for the list of targets.
SHELL := /bin/bash
.DEFAULT_GOAL := help

-include .env
export

UV      ?= uv
COMPOSE ?= docker compose
PG_USER ?= $(or $(POSTGRES_USER),jobpulse)
PG_DB   ?= $(or $(POSTGRES_DB),jobpulse)

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"; printf "Usage: make <target>\n\n"} /^[a-zA-Z0-9_-]+:.*?##/ { printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) }' $(MAKEFILE_LIST)

##@ Setup and stack
.PHONY: setup up down nuke psql
setup: ## Install Python deps (uv) and pre-commit hooks
	$(UV) sync --all-groups
	$(UV) run pre-commit install
	@test -f .env || (cp .env.example .env && echo "created .env from .env.example")

up: ## Start the local stack, wait until healthy, apply migrations
	$(COMPOSE) up -d --wait
	$(UV) run python -m jobpulse.migrate

down: ## Stop the stack (data volume is kept)
	$(COMPOSE) down

nuke: ## Stop the stack AND delete all local data (asks first)
	@read -p "This deletes the Postgres volume with all data. Type 'yes' to continue: " ans; \
	  [ "$$ans" = "yes" ] && $(COMPOSE) down -v || echo "aborted"

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres psql -U $(PG_USER) -d $(PG_DB)

##@ Pipeline
.PHONY: migrate ingest build-core retention
migrate: ## Apply SQL migrations to core
	$(UV) run python -m jobpulse.migrate

ingest: ## Ingest all sources (real network, rate-limited), then rebuild core.vacancies
	$(UV) run python -m jobpulse.ingestion.pipeline --source $(or $(SOURCE),all) $(if $(SINCE),--since $(SINCE))
	$(UV) run python -m jobpulse.clean.build_core

build-core: ## Rebuild core.vacancies from raw tables
	$(UV) run python -m jobpulse.clean.build_core

retention: ## Apply the retention policy (DRY=1 for a dry run)
	$(UV) run python -m jobpulse.clean.retention $(if $(DRY),--dry-run)

##@ Retrieval and RAG
.PHONY: embed ask eval eval-retrieval rag-golden rag-fixture
embed: ## Chunk all canonical vacancies and embed new chunks with bge-m3 (downloads ~2.3 GB once)
	$(UV) run python -m jobpulse.embeddings.index

ask: ## Grounded answer with citations: make ask Q="Which skills ... ?" [ARGS="--region EU_REMOTE"]
	@test -n "$(Q)" || (echo 'usage: make ask Q="your question"' && exit 2)
	$(UV) run python -m jobpulse.retrieval.rag "$(Q)" $(ARGS)

eval-retrieval: ## Retrieval metrics on the dev DB (full golden set) → docs/evaluation.md
	$(UV) run python -m jobpulse.evaluation.retrieval_eval

eval: ## All evaluations: dev retrieval, CI fixture gate (with thresholds), extraction
	$(UV) run python -m jobpulse.evaluation.retrieval_eval
	$(UV) run python -m jobpulse.evaluation.retrieval_eval --fixture --check
	$(UV) run python -m jobpulse.evaluation.extraction_eval

eval-answers: ## RAG answers, extractive vs local LLM, two prompts and three question sets (needs Ollama)
	$(UV) run python -m jobpulse.evaluation.answer_eval

embed-benchmark: ## bge-m3 vs multilingual-e5-large on 20 meaning-level queries (needs both models cached)
	$(UV) run python -m jobpulse.evaluation.embed_benchmark

rag-golden: ## Re-draft unverified RAG golden questions from their rules (verified ones are kept)
	$(UV) run python scripts/draft_rag_golden.py

rag-fixture: ## Rebuild the CI fixture (60 vacancies, ≤300-char snippets, bge-m3 vectors)
	$(UV) run python -m jobpulse.evaluation.rag_fixture build

##@ Extraction and evaluation
.PHONY: extract reextract label-sample label label-status eval-extraction bakeoff
extract: ## LLM extraction of new vacancies (LIMIT=50 PROVIDER=ollama|gemini|rules MODEL=...)
	$(UV) run python -m jobpulse.extraction.extractor $(if $(LIMIT),--limit $(LIMIT)) $(if $(PROVIDER),--provider $(PROVIDER)) $(if $(MODEL),--model $(MODEL))

reextract: ## Re-extract everything with another prompt/model (PROMPT=extract_v2 MODEL=...)
	$(UV) run python -m jobpulse.extraction.extractor --prompt $(or $(PROMPT),current) $(if $(MODEL),--model $(MODEL)) $(if $(PROVIDER),--provider $(PROVIDER))

label-sample: ## Draw the stratified golden sample for hand-labelling (N=50)
	$(UV) run python -m jobpulse.evaluation.labeling_cli sample --n $(or $(N),50)

label: ## Hand-label the golden sample (interactive)
	$(UV) run python -m jobpulse.evaluation.labeling_cli label

label-status: ## How many golden items are confirmed
	$(UV) run python -m jobpulse.evaluation.labeling_cli status

eval-extraction: ## Extraction accuracy vs hand labels → docs/evaluation.md
	$(UV) run python -m jobpulse.evaluation.extraction_eval

bakeoff: ## Compare local models on 10 vacancies (needs Ollama)
	$(UV) run python scripts/bakeoff_extraction.py --n $(or $(N),10)

##@ dbt
DBT := cd dbt/jobpulse && DBT_PROFILES_DIR=. $(UV) run --project ../.. dbt
.PHONY: dbt-seed dbt-build dbt-test dbt-docs dbt-freshness
dbt-seed: ## Load seeds (taxonomy, FX)
	$(DBT) seed

dbt-build: ## Seeds + models + tests
	$(DBT) build

dbt-test: ## dbt tests only
	$(DBT) test

dbt-freshness: ## Source freshness check
	$(DBT) source freshness

dbt-docs: ## Generate dbt docs (open target/index.html or `dbt docs serve`)
	$(DBT) docs generate

##@ Orchestration (Dagster)
DAGSTER_EXEC := $(COMPOSE) exec -T dagster-webserver dagster asset materialize -m jobpulse.orchestration.definitions
PARTITIONED := group:ingestion or group:core or group:extraction
YESTERDAY := $(shell date -u -v-1d +%Y-%m-%d 2>/dev/null || date -u -d yesterday +%Y-%m-%d)
.PHONY: dagster dagster-dev materialize backfill
obs-up: ## OPTIONAL self-hosted Langfuse on :3100 (~2.5 GB RAM; secrets in .env.obs)
	bash scripts/obs_env.sh .env.obs
	docker compose -f docker-compose.obs.yml --env-file .env.obs up -d --wait
	@echo "Langfuse UI: http://localhost:3100 — set LANGFUSE_HOST=http://localhost:3100 and the OBS_*_KEY values in .env"

obs-down: ## Stop the self-hosted Langfuse (data volumes kept)
	docker compose -f docker-compose.obs.yml --env-file .env.obs down

obs-stats: ## Memory of the observability containers
	docker stats --no-stream $$(docker compose -f docker-compose.obs.yml --env-file .env.obs ps -q)

dagster: ## Open the Dagster UI (started by `make up`)
	@echo "Dagster UI: http://localhost:$${DAGSTER_PORT:-3000}"; open "http://localhost:$${DAGSTER_PORT:-3000}" 2>/dev/null || true

dagster-dev: ## Run Dagster locally without Docker (UI on :3000, state in data/dagster_home)
	mkdir -p data/dagster_home && DAGSTER_HOME=$(CURDIR)/data/dagster_home $(UV) run dagster dev -m jobpulse.orchestration.definitions

materialize: ## Materialize one day end to end in Docker (DAY=YYYY-MM-DD, default yesterday UTC)
	$(DAGSTER_EXEC) --select "$(PARTITIONED)" --partition $(or $(DAY),$(YESTERDAY))
	$(DAGSTER_EXEC) --select "group:marts"

backfill: ## Backfill a date range, one run per asset (START=2026-11-19 END=2026-11-30)
	@test -n "$(START)" -a -n "$(END)" || (echo "usage: make backfill START=YYYY-MM-DD END=YYYY-MM-DD"; exit 2)
	$(DAGSTER_EXEC) --select "$(PARTITIONED)" --partition-range "$(START)...$(END)"
	$(DAGSTER_EXEC) --select "group:marts"

##@ Quality
.PHONY: lint fmt typecheck test test-unit test-int ci
drills: ## All failure drills on the test DB → evaluation/reports/drills_<date>.json
	JOBPULSE_DRILL_REPORT=1 $(UV) run pytest tests/drills -m drill -q

drill-%: ## One drill: make drill-a | b | c | d | f | g | h | retention (see docs/runbook.md)
	JOBPULSE_DRILL_REPORT=1 $(UV) run pytest tests/drills -m drill -q -k "test_$*_"

ingest-abort-pending: ## Drop dlt packages left by a failed load (SOURCE=himalayas), see runbook
	$(UV) run python -m jobpulse.ingestion.pipeline --source $(or $(SOURCE),all) --abort-pending

embed-switch: ## Blue/green embedding switch: ACTION=status|prepare|switch|retire MODEL=… MODEL_ID=…
	$(UV) run python -m jobpulse.embeddings.switch $(or $(ACTION),status) $(if $(MODEL),--model $(MODEL)) $(if $(MODEL_ID),--model-id '$(MODEL_ID)')

api: ## REST API on http://127.0.0.1:8010 (docs at /docs); loads bge-m3 on the first search
	uv run uvicorn --factory jobpulse.api.app:main_app --host 127.0.0.1 --port $${API_PORT:-8010}

mcp: ## MCP server on stdio (client setup: docs/mcp.md)
	uv run python -m jobpulse.mcp_server.server

demo: ## Fresh-clone demo data: committed 60-vacancy fixture → core, rules extraction, index, dbt (FORCE=1 replaces data)
	$(UV) run python -m jobpulse.demo $(if $(FORCE),--force)
	$(MAKE) dbt-build
	@echo "Demo data loaded. Next: 'make api' and 'make frontend-dev' (http://127.0.0.1:5173), or 'make app-up'; Dagster UI: http://localhost:$${DAGSTER_PORT:-3000}"

demo-publish: ## Public-safe snapshot (marts + ≤300-char text) → DEMO_DATABASE_URL (Neon), see infra/terraform
	$(UV) run python -m jobpulse.serving.demo_publish

app-up: ## API (:8010) + UI (:8095) in Docker, profile "app" (API needs ~2.5 GB of Docker memory)
	docker compose --profile app up -d --build api frontend

app-down: ## Stop the API and UI containers
	docker compose --profile app stop api frontend

demo-export: ## Static JSON snapshot for the Pages demo → frontend/public/demo (loads bge-m3)
	uv run python -m jobpulse.serving.demo_export

FRONTEND_NODE ?= $(HOME)/.nvm/versions/node/v26.13.1/bin
NPM = PATH="$(FRONTEND_NODE):$$PATH" npm --prefix frontend

frontend-install: ## Install frontend deps (Node ≥ 24, see frontend/.nvmrc)
	$(NPM) ci

frontend-dev: ## Vite dev server on http://127.0.0.1:5173 (needs `make api`)
	$(NPM) run dev

frontend-check: ## Frontend: API types current, tsc, eslint, prettier, vitest, build
	$(NPM) run check:api && $(NPM) run typecheck && $(NPM) run lint && $(NPM) run format:check && $(NPM) test && $(NPM) run build

openapi: ## Regenerate openapi.json (the frontend's typed client is generated from it)
	uv run python scripts/export_openapi.py

lint: ## Ruff lint + format check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

fmt: ## Auto-format and fix lint
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

typecheck: ## mypy --strict on src/
	$(UV) run mypy

test: ## All Python tests (integration tests need `make up`)
	$(UV) run pytest --cov --cov-report=term-missing:skip-covered

test-unit: ## Unit tests only
	$(UV) run pytest -m "unit"

test-int: ## Integration tests only (needs Postgres)
	$(UV) run pytest -m "integration"

ci: lint typecheck test ## Everything CI runs for Python
