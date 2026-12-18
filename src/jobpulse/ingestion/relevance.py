"""Relevance filters applied BEFORE anything is stored.

1. Role filter: keep Data/AI engineering roles only (title + source tags).
2. Location filter (global sources only): keep remote roles a candidate living in the EU (or
   Ukraine) can apply to — worldwide, Europe/EMEA, or an EU/EEA/UK/CH country.

Both are deliberately simple keyword rules: transparent, testable, and the drop counts are
logged so we can see what we lose.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

ROLE_PATTERNS: tuple[str, ...] = (
    r"data\s*engineer",
    r"data\s*engineering",
    r"analytics\s*engineer",
    r"\betl\b",
    r"\belt\b",
    r"\bdbt\b",
    r"airflow",
    r"\bspark\b",
    r"pyspark",
    r"databricks",
    r"snowflake",
    r"data\s*platform",
    r"data\s*architect",
    r"data\s*warehouse",
    r"\bdwh\b",
    r"big\s*data",
    r"data\s*pipeline",
    r"data\s*ops",
    r"\bml\s*engineer",
    r"machine\s*learning\s*engineer",
    r"\bmlops\b",
    r"\bai\s*engineer",
    r"\bllm",
    r"\brag\b",
    r"genai|generative\s*ai",
    r"\bbi\s*engineer",
    r"data\s*infrastructure",
    r"інженер\s*(з\s*)?даних",
    r"инженер\s*(по\s*)?данн",
)
_ROLE_RE = re.compile("|".join(ROLE_PATTERNS), re.IGNORECASE)

EU_COUNTRIES: frozenset[str] = frozenset(
    {
        "austria", "belgium", "bulgaria", "croatia", "cyprus", "czechia", "czech republic",
        "denmark", "estonia", "finland", "france", "germany", "greece", "hungary", "ireland",
        "italy", "latvia", "lithuania", "luxembourg", "malta", "netherlands", "poland",
        "portugal", "romania", "slovakia", "slovenia", "spain", "sweden", "iceland",
        "liechtenstein", "norway", "switzerland", "united kingdom", "uk", "ukraine",
    }
)  # fmt: skip

EU_REGION_WORDS = ("europe", "emea", "european union", "worldwide", "anywhere", "global", "cet")
NON_EU_ONLY_MARKERS = (
    "us only",
    "usa only",
    "u.s. only",
    "canada only",
    "latam",
    "latin america",
    "north america",
    "asia",
    "apac",
    "oceania",
    "australia",
)


def is_relevant_role(title: str | None, tags: Iterable[str] = ()) -> bool:
    text = " ".join([title or "", *tags])
    return bool(_ROLE_RE.search(text))


def is_eu_compatible(locations: Iterable[str], *, empty_means_worldwide: bool) -> bool:
    """`locations` are free-text restrictions from the source ("Poland", "US Only", "Europe")."""
    locs = [loc.strip().lower() for loc in locations if loc and loc.strip()]
    if not locs:
        return empty_means_worldwide
    for loc in locs:
        if loc.removesuffix(" only") in EU_COUNTRIES or any(w in loc for w in EU_REGION_WORDS):
            return True
        if any(c in loc for c in EU_COUNTRIES if len(c) > 3):
            return True
    return False


def drop_reason(
    title: str | None,
    tags: Iterable[str],
    locations: Iterable[str] | None,
    *,
    empty_means_worldwide: bool = True,
) -> str | None:
    """None if the item should be kept, else a short reason for the drop log."""
    tags = list(tags)
    if not is_relevant_role(title, tags):
        return "role"
    if locations is not None and not is_eu_compatible(
        locations, empty_means_worldwide=empty_means_worldwide
    ):
        return "location"
    return None
