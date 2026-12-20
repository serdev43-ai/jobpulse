"""Golden extraction labels: evaluation/golden/extraction_labels.jsonl.

One JSON object per line: {vacancy_id, content_hash, source, lang, has_salary, title,
label: {...VacancyExtractionV1 fields...} | null, labeled_by: "human" | "assistant" | null,
confirmed_at}. No vacancy text is stored here (the file is public); the labelling CLI reads text
from the DB.

labeled_by="assistant" marks labels written by an AI model, not by a person
(read from the redacted text, independently of any extractor output). They are a usable gold set
but not a human one: reports always say who labelled, and the owner can review each item with
`make label`, which turns it into labeled_by="human".
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LABELS_PATH = Path("evaluation/golden/extraction_labels.jsonl")


def read_labels(path: Path = LABELS_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def write_labels(items: list[dict[str, Any]], path: Path = LABELS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(i, ensure_ascii=False, sort_keys=True) + "\n" for i in items),
        encoding="utf-8",
    )


LABELERS = ("human", "assistant")


def gold(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every item with a finished label, human or assistant."""
    return [
        i
        for i in items
        if i.get("label") and i.get("labeled_by") in LABELERS and i.get("confirmed_at")
    ]


def confirmed(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        i
        for i in items
        if i.get("label") and i.get("labeled_by") == "human" and i.get("confirmed_at")
    ]
