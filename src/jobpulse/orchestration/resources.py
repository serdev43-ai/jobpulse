"""Dagster resources. Values come from env (pydantic Settings); secrets stay out of run config."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import dagster as dg
import psycopg

from jobpulse.config import Settings, get_settings
from jobpulse.extraction.extractor import build_provider
from jobpulse.extraction.providers.base import LLMProvider
from jobpulse.extraction.taxonomy import load_taxonomy


class PostgresResource(dg.ConfigurableResource):  # type: ignore[type-arg]
    """The jobpulse database. `database_url` comes from the DATABASE_URL env var."""

    database_url: str

    def settings(self) -> Settings:
        return get_settings().model_copy(update={"database_url": self.database_url})

    @contextmanager
    def connect(self) -> Iterator[psycopg.Connection[Any]]:
        with psycopg.connect(self.database_url) as conn:
            yield conn


class LLMResource(dg.ConfigurableResource):  # type: ignore[type-arg]
    """Which extraction provider/model to use (LLM_PROVIDER / LLM_MODEL)."""

    provider: str
    model: str

    def apply(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"llm_provider": self.provider, "llm_model": self.model})

    def build(self, settings: Settings) -> LLMProvider:
        s = self.apply(settings)
        return build_provider(s, load_taxonomy(s.taxonomy_path, s.taxonomy_fuzzy_threshold))
