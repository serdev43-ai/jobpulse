"""Drill bookkeeping: each drill records what it observed; `make drills` writes one report.

The report (evaluation/reports/drills_<date>.json) holds the counts quoted in docs/runbook.md,
so the runbook numbers come from a run, not from memory. Only written when JOBPULSE_DRILL_REPORT
is set (the Makefile sets it), so ordinary `make test` runs leave the tree untouched.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
_RESULTS: dict[str, dict[str, Any]] = {}


@pytest.fixture
def record(request: pytest.FixtureRequest) -> Iterator[Callable[..., None]]:
    name = request.node.name.removeprefix("test_")
    entry: dict[str, Any] = {}

    def _record(**facts: Any) -> None:
        entry.update(facts)

    yield _record
    _RESULTS[name] = entry


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if not _RESULTS or not os.environ.get("JOBPULSE_DRILL_REPORT"):
        return
    now = datetime.now(UTC)
    out = ROOT / "evaluation" / "reports" / f"drills_{now.date().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    drills = {**previous.get("drills", {}), **_RESULTS}
    report = {
        "generated_at": now.isoformat(timespec="seconds"),
        "drills": dict(sorted(drills.items())),
    }
    out.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
