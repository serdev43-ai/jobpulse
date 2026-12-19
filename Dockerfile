# One image for the Dagster webserver, daemon and runs (same code everywhere, no drift).
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    DAGSTER_HOME=/opt/dagster/home \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first: this layer is reused until uv.lock changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY dbt ./dbt
RUN uv sync --frozen --no-dev \
    && cd dbt/jobpulse && DBT_PROFILES_DIR=. dbt parse --quiet

COPY docker/dagster/dagster.yaml docker/dagster/workspace.yaml /opt/dagster/home/

RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/data /opt/dagster/home/storage \
    && chown -R app /app/data /app/dbt /opt/dagster/home
USER app

EXPOSE 3000
