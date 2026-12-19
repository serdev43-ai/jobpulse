"""Helpers for RSS sources (DOU, Djinni).

RSS feeds are consumed the way a feed reader does: one GET per feed per run, no visits to the
vacancy pages (see docs/sources.md for why).
"""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime
from typing import Any

import feedparser

_SALARY_RE = re.compile(
    r"(?P<cur>\$|€|£)?\s*(?:від|от|from)?\s*(?P<min>\d[\d\s]*)\s*(?:[–—-]\s*(?P<max>\d[\d\s]*))?"
    r"\s*(?P<cur2>\$|€|£|грн|uah|usd|eur)?",
    re.IGNORECASE,
)
_CURRENCY = {
    "$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "грн": "UAH",
    "uah": "UAH",
}


class EmptyFeedError(ValueError):
    """The body is not a feed at all (empty or not XML) - fail loudly instead of 'zero jobs'."""


def parse_feed(text: str) -> list[dict[str, Any]]:
    parsed = feedparser.parse(text)
    if not parsed.entries and (not text.strip() or "rss" not in parsed.get("version", "")):
        # An empty feed is still <rss><channel/></rss>; an empty or broken body is an error.
        raise EmptyFeedError(f"no RSS document in response ({len(text)} chars)")
    return [dict(e) for e in parsed.entries]


def entry_published(entry: dict[str, Any]) -> datetime | None:
    st = entry.get("published_parsed") or entry.get("updated_parsed")
    if st is None:
        return None
    return datetime.fromtimestamp(calendar.timegm(st), tz=UTC)


def parse_salary(segment: str) -> tuple[float | None, float | None, str | None]:
    """Parse '$4000–5200', 'від $3000', 'до 60000 грн' → (min, max, currency). Monthly on DOU."""
    seg = segment.strip()
    if not re.search(r"\d", seg) or not re.search(r"\$|€|£|грн|uah|usd|eur", seg, re.I):
        return None, None, None
    m = _SALARY_RE.search(seg)
    if not m:
        return None, None, None
    cur_sym = (m.group("cur") or m.group("cur2") or "").lower()
    currency = _CURRENCY.get(cur_sym)
    lo = float(m.group("min").replace(" ", "")) if m.group("min") else None
    hi = float(m.group("max").replace(" ", "")) if m.group("max") else None
    if re.match(r"^\s*(до|up to)\b", seg, re.IGNORECASE):
        lo, hi = None, lo
    elif hi is None and lo is not None and not re.match(r"^\s*(від|от|from)\b", seg, re.I):
        hi = lo
    return lo, hi, currency
