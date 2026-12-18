"""Model bake-off for extraction on the same N vacancies (needs Ollama with the models pulled).

    uv run python scripts/bakeoff_extraction.py --models qwen2.5:7b-instruct llama3.1:8b --n 10

Reports per model: validation-failure rate, mean/p95 latency, mean input/output tokens.
Accuracy comes from `make eval-extraction` once the golden set is labelled. Nothing is written
to core.* — this is an experiment; results go to evaluation/reports/bakeoff_<date>.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from jobpulse.config import get_settings
from jobpulse.extraction.extractor import VacancyInput, extract_one, vacancy_text
from jobpulse.extraction.prompts import load_prompt
from jobpulse.extraction.providers.ollama import OllamaProvider
from jobpulse.extraction.schema import json_schema


async def run(models: list[str], n: int) -> dict[str, dict[str, float]]:
    s = get_settings()
    prompt = load_prompt(s.extract_prompt)
    with psycopg.connect(s.database_url, row_factory=dict_row) as conn:
        rows = conn.execute(
            """SELECT * FROM core.vacancies WHERE is_canonical
               ORDER BY md5(vacancy_id) LIMIT %s""",
            (n,),
        ).fetchall()
    vacs = [
        VacancyInput(r["vacancy_id"], r["content_hash"], r["title"], r["company"], vacancy_text(r))
        for r in rows
    ]
    report: dict[str, dict[str, float]] = {}
    for model in models:
        p = OllamaProvider(
            model, s.ollama_base_url, timeout_s=s.llm_timeout_s, num_ctx=s.ollama_num_ctx
        )
        outs = [
            await extract_one(p, prompt, v, schema=json_schema(), max_attempts=1, seed=s.llm_seed)
            for v in vacs
        ]
        await p.aclose()
        calls = [c.result for o in outs for c in o.calls if c.result]
        lat = sorted(c.latency_ms for c in calls) or [0]
        report[model] = {
            "n": len(outs),
            "validation_failure_rate": sum(o.status == "invalid" for o in outs) / max(len(outs), 1),
            "failed": sum(o.status == "failed" for o in outs),
            "latency_ms_mean": statistics.mean(lat),
            "latency_ms_p95": lat[int(0.95 * (len(lat) - 1))],
            "input_tokens_mean": statistics.mean([c.input_tokens for c in calls] or [0]),
            "output_tokens_mean": statistics.mean([c.output_tokens for c in calls] or [0]),
        }
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["qwen2.5:7b-instruct", "llama3.1:8b"])
    ap.add_argument("--n", type=int, default=10)
    args = ap.parse_args()
    report = asyncio.run(run(args.models, args.n))
    out = Path("evaluation/reports") / f"bakeoff_{datetime.now(UTC):%Y-%m-%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
