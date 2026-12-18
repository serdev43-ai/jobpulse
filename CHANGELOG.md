# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), entries derived from conventional commits.

## [Unreleased]

### Added
- Project scaffold: uv (Python 3.12), ruff, mypy strict, pytest markers, pre-commit with gitleaks.
- Docker Compose with Postgres 16 + pgvector, schemas `raw`, `core`, `analytics`, `dagster`.
- Settings via pydantic-settings, structlog JSON logging.
- GitHub Actions CI: lint + types, unit tests, integration tests against a pgvector service, secret scan.
- ADR 0001 (record decisions), ADR 0002 (Postgres + pgvector as single store).
