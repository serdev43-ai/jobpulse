"""Application settings.

All configuration comes from environment variables (optionally a local `.env`), so the same
code runs on a laptop, in Docker Compose and in CI without code changes. `.env.example`
documents every variable.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed settings; unknown env vars are ignored so the container env can hold extras."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    # --- storage -----------------------------------------------------------------------
    database_url: str = Field(
        default="postgresql://jobpulse:jobpulse@localhost:5432/jobpulse",
        description="SQLAlchemy/psycopg style URL of the warehouse database.",
    )

    # --- LLM / embeddings --------------------------------------------------------------
    # rules = deterministic keyword baseline (no LLM); fake = scripted responses for tests.
    llm_provider: Literal["ollama", "gemini", "rules", "fake"] = "ollama"
    llm_model: str = "qwen2.5:7b-instruct"
    ollama_base_url: str = "http://localhost:11434"
    llm_timeout_s: float = 180.0
    llm_concurrency: int = Field(default=2, ge=1, le=16)
    llm_seed: int = 42
    llm_max_attempts: int = Field(default=3, ge=1, le=5, description="1 call + repair turns.")
    ollama_num_ctx: int = Field(default=8192, ge=2048)
    extract_prompt: str = Field(default="extract_v1", description="Prompt file stem in use.")
    # List prices for API providers (USD per 1M tokens) to estimate cost; None = unknown.
    llm_price_input_per_mtok: float | None = None
    llm_price_output_per_mtok: float | None = None
    taxonomy_path: str = "dbt/jobpulse/seeds/skill_taxonomy.csv"
    taxonomy_fuzzy_threshold: float = Field(default=92.0, ge=50, le=100)
    gemini_api_key: SecretStr | None = None
    gemini_rpm: int = Field(default=10, ge=1)
    embed_provider: Literal["onnx", "hashing"] = Field(
        default="onnx", description="onnx = bge-m3 ONNX on CPU; hashing = tests only."
    )
    embed_model: str = "BAAI/bge-m3"
    embed_cache_dir: str = Field(
        default="data/models", description="Where model files are downloaded (not in git)."
    )
    embed_batch_size: int = Field(default=16, ge=1, le=256)
    # --- Retrieval / RAG ---
    rrf_k: int = Field(default=60, ge=1, description="Reciprocal Rank Fusion constant.")
    retrieval_candidates: int = Field(default=50, ge=5, le=500)
    max_chunks_per_vacancy: int = Field(default=2, ge=1, le=10)
    hnsw_ef_search: int = Field(default=80, ge=10, le=1000)
    rag_top_k: int = Field(default=8, ge=1, le=20)
    answer_prompt: str = Field(default="answer_v2", description="RAG answer prompt file stem.")

    # --- observability (optional) ------------------------------------------------------
    # --- API / MCP serving ---
    api_database_url: str | None = Field(
        default=None,
        description="Read-only DSN for API/MCP (jobpulse_api role); falls back to DATABASE_URL.",
    )
    api_db_password: SecretStr | None = Field(
        default=None, description="Password migrate sets on the jobpulse_api login role."
    )
    api_cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        description="Comma-separated origins allowed by CORS.",
    )
    api_ask_per_minute: int = Field(default=6, ge=1, description="Token-bucket refill for /ask.")
    api_ask_burst: int = Field(default=3, ge=1)
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    langfuse_environment: str = Field(
        default="development", description="Langfuse environment tag (lowercase, a-z0-9_-)."
    )
    # --- Orchestration (Dagster) ---
    partitions_start_date: str = Field(
        default="2026-11-19", description="First daily partition (first day with real data)."
    )
    taxonomy_review_threshold: int = Field(
        default=20, ge=1, description="Unmapped skills that trigger a taxonomy-review run."
    )
    reextract_on_prompt_change: bool = Field(
        default=False,
        description="Launch re-extraction automatically when the prompt version changes "
        "(default: only alert).",
    )

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    # --- ingestion ---------------------------------------------------------------------
    user_agent: str = "jobpulse-portfolio/0.1 (+https://github.com/serdev43-ai/jobpulse)"
    rate_limit_rps: float = Field(default=0.5, gt=0, description="Requests per second per host.")
    http_timeout_s: float = 30.0
    http_backoff_s: float = Field(
        default=2.0,
        gt=0,
        description="Base of the exponential retry backoff (2, 4, 8 … s + jitter).",
    )
    http_max_attempts: int = Field(default=5, ge=1)
    http_cache_dir: str | None = Field(
        default=None, description="If set, raw HTTP responses are cached on disk (dev only)."
    )
    http_cache_ttl_s: int = Field(default=6 * 3600, ge=0)
    ingest_lookback_days: int = Field(default=30, ge=1)
    dlt_pipelines_dir: str = Field(
        default="data/dlt", description="Local dlt working dir; state itself lives in Postgres."
    )

    # --- logging -----------------------------------------------------------------------
    log_level: str = "INFO"
    log_json: bool = True

    @property
    def langfuse_enabled(self) -> bool:
        return self.langfuse_public_key is not None and self.langfuse_secret_key is not None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton (cached; tests call `get_settings.cache_clear()`)."""
    return Settings()
