"""Deterministic identifiers.

IDs are hashes of natural keys, so re-running any step produces the same IDs — the basis of
idempotent upserts and of the LLM cache (content_hash changes only when the text changes).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata


def sha256_hex(*parts: str) -> str:
    h = hashlib.sha256()
    for i, part in enumerate(parts):
        if i:
            h.update(b"\x1f")  # unit separator: ("ab","c") != ("a","bc")
        h.update(part.encode("utf-8"))
    return h.hexdigest()


def vacancy_id(source: str, source_item_id: str) -> str:
    return sha256_hex(f"{source}:{source_item_id}")


def normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", title)).strip()


def content_hash(title: str, description_clean: str) -> str:
    return sha256_hex(normalize_title(title) + "\n" + description_clean)
