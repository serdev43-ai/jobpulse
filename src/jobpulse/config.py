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
    llm_provider: Literal["ollama", "gemini", "fake"] = "ollama"
    llm_model: str = "qwen2.5:7b-instruct"
    ollama_base_url: str = "http://localhost:11434"
    llm_timeout_s: float = 180.0
    llm_concurrency: int = Field(default=2, ge=1, le=16)
    gemini_api_key: SecretStr | None = None
    gemini_rpm: int = Field(default=10, ge=1)
    embed_provider: Literal["local", "ollama", "fake"] = "local"
    embed_model: str = "BAAI/bge-m3"

    # --- observability (optional) ------------------------------------------------------
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None

    # --- ingestion ---------------------------------------------------------------------
    user_agent: str = "jobpulse-portfolio/0.1 (+https://github.com/jobpulse-portfolio)"
    rate_limit_rps: float = Field(default=0.5, gt=0, description="Requests per second per host.")
    http_timeout_s: float = 30.0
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
