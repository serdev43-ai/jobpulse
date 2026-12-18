"""Cross-source duplicate grouping.

The same vacancy is often posted on several boards. Two vacancies are duplicates if:
  * exact: they have the same content_hash, or
  * near: different sources, published within ±7 days, and pg_trgm similarity of their
    `dedup_key` (normalised company + title) ≥ threshold (0.8 by default, see ADR 0003).
Pairs come from SQL (trigram index); grouping is a union-find in Python. The canonical row of
a group is the earliest `first_seen_at` (ties → smallest vacancy_id), and `dup_group_id` is the
canonical vacancy_id, so IDs are stable across reruns.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from datetime import datetime

_LEGAL_SUFFIXES = re.compile(
    r"\b(inc|llc|ltd|limited|gmbh|ag|corp|corporation|s\.?a|b\.?v|sp\.? z o\.?o|oy|ab|тов|тзов|ооо)\b\.?",
    re.IGNORECASE,
)
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)

DEFAULT_SIMILARITY = 0.8
DEFAULT_WINDOW_DAYS = 7


def dedup_key(company: str | None, title: str) -> str:
    comp = _LEGAL_SUFFIXES.sub(" ", unicodedata.normalize("NFKC", company or "")).lower()
    text = f"{comp} {unicodedata.normalize('NFKC', title).lower()}"
    return re.sub(r"\s+", " ", _NON_WORD.sub(" ", text)).strip()


class _UnionFind:
    def __init__(self, items: Iterable[str]) -> None:
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:  # path compression
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def group_duplicates(
    first_seen: Mapping[str, datetime], pairs: Iterable[tuple[str, str]]
) -> dict[str, tuple[str, bool]]:
    """Return {vacancy_id: (dup_group_id, is_canonical)} for every id in `first_seen`."""
    uf = _UnionFind(first_seen)
    for a, b in pairs:
        if a in first_seen and b in first_seen:
            uf.union(a, b)
    members: dict[str, list[str]] = {}
    for vid in first_seen:
        members.setdefault(uf.find(vid), []).append(vid)
    result: dict[str, tuple[str, bool]] = {}
    for group in members.values():
        canonical = min(group, key=lambda v: (first_seen[v], v))
        for vid in group:
            result[vid] = (canonical, vid == canonical)
    return result
