"""Metadata filters shared by every retriever.

Filters are applied inside each candidate query (not after fusion), so a filtered search still
returns `candidates` rows per retriever. Seniority / remote policy live in the dbt mart
`analytics.fct_vacancy` (current extraction); region / source / date in core.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Filters:
    region: str | None = None  # UA | EU_REMOTE | OTHER
    seniority: str | None = None  # intern | junior | middle | senior | lead
    remote_policy: str | None = None
    source: str | None = None
    published_after: datetime | None = None

    @property
    def needs_mart(self) -> bool:
        return self.seniority is not None or self.remote_policy is not None

    def sql(self, alias: str = "v", mart_alias: str = "f") -> tuple[str, dict[str, Any]]:
        """SQL predicate (starting with AND, or empty) + named params."""
        parts: list[str] = []
        params: dict[str, Any] = {}
        if self.region:
            parts.append(f"{alias}.region = %(f_region)s")
            params["f_region"] = self.region
        if self.source:
            parts.append(f"{alias}.source = %(f_source)s")
            params["f_source"] = self.source
        if self.published_after:
            parts.append(f"{alias}.published_at >= %(f_after)s")
            params["f_after"] = self.published_after
        if self.seniority:
            parts.append(f"{mart_alias}.seniority = %(f_seniority)s")
            params["f_seniority"] = self.seniority
        if self.remote_policy:
            parts.append(f"{mart_alias}.remote_policy = %(f_remote)s")
            params["f_remote"] = self.remote_policy
        return "".join(f" AND {p}" for p in parts), params

    @property
    def needs_core(self) -> bool:
        return bool(self.region or self.source or self.published_after)

    def joins(self, alias: str = "v", mart_alias: str = "f") -> str:
        """Only the joins a filter needs: an unfiltered vector query stays a plain
        `ORDER BY embedding <=> q LIMIT n` on core.chunks, the shape the HNSW index serves."""
        join = ""
        if self.needs_core:
            join = f"JOIN core.vacancies {alias} ON {alias}.vacancy_id = c.vacancy_id"
        if self.needs_mart:
            join += f" JOIN analytics.fct_vacancy {mart_alias} ON {mart_alias}.vacancy_id = c.vacancy_id"
        return join
