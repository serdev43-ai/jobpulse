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

up: ## Start the local stack and wait until Postgres is healthy
	$(COMPOSE) up -d --wait

down: ## Stop the stack (data volume is kept)
	$(COMPOSE) down

nuke: ## Stop the stack AND delete all local data (asks first)
	@read -p "This deletes the Postgres volume with all data. Type 'yes' to continue: " ans; \
	  [ "$$ans" = "yes" ] && $(COMPOSE) down -v || echo "aborted"

psql: ## Open psql inside the Postgres container
	$(COMPOSE) exec postgres psql -U $(PG_USER) -d $(PG_DB)

##@ Quality
.PHONY: lint fmt typecheck test test-unit test-int ci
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
