"""Golden extraction labels: evaluation/golden/extraction_labels.jsonl.

One JSON object per line: {vacancy_id, content_hash, source, lang, has_salary, title,
label: {...VacancyExtractionV1 fields...} | null, labeled_by: "human" | null, confirmed_at}.
No vacancy text is stored here (the file is public); the labelling CLI reads text from the DB.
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


def confirmed(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        i
        for i in items
        if i.get("label") and i.get("labeled_by") == "human" and i.get("confirmed_at")
    ]
