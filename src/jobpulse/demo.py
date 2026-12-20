"""`make demo`: a working local database from a fresh clone, without touching any source.

    uv run python -m jobpulse.demo [--force]       # then dbt build (make demo does both)

Loads the committed retrieval fixture (evaluation/fixtures/rag: 60 real vacancies with
≤300-character snippets and precomputed bge-m3 vectors) into `core`, runs the rules extractor
and builds the index, so trends, salaries and search work right after `make up` with no network
calls and no 2.3 GB model download. Search queries still need bge-m3 to embed the question; the
first search downloads it (see README). Run the real pipeline with `make ingest` instead.

Refuses to run on a database that already holds vacancies unless --force, because the fixture
load replaces core.vacancies.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

import psycopg

from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.embedder import PrecomputedEmbedder
from jobpulse.embeddings.index import build_index
from jobpulse.evaluation.rag_fixture import FIXTURE_DIR, load_into, read_jsonl, to_doc
from jobpulse.extraction.extractor import run_extraction
from jobpulse.extraction.providers.rules import RulesProvider
from jobpulse.extraction.taxonomy import load_taxonomy
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)
ROOT = Path(__file__).resolve().parents[2]


class DemoRefusedError(RuntimeError):
    pass


@dataclass(frozen=True)
class DemoStats:
    vacancies: int
    extracted: int
    chunks: int


def load_demo(
    settings: Settings, *, force: bool = False, fixture_dir: Path | None = None
) -> DemoStats:
    fdir = fixture_dir or ROOT / FIXTURE_DIR
    vacancies = read_jsonl(fdir / "vacancies.jsonl")
    meta = json.loads((fdir / "meta.json").read_text())
    with psycopg.connect(settings.database_url) as conn:
        row = conn.execute("SELECT count(*) FROM core.vacancies").fetchone()
        existing = int(row[0]) if row else 0
        if existing and not force:
            raise DemoRefusedError(
                f"core.vacancies already has {existing} rows; `make demo` would replace them. "
                "Use FORCE=1 (or --force) if that is what you want."
            )
        load_into(conn, vacancies)
        conn.commit()

    taxonomy = load_taxonomy(str(ROOT / settings.taxonomy_path), settings.taxonomy_fuzzy_threshold)
    summary = asyncio.run(run_extraction(settings=settings, provider=RulesProvider(taxonomy)))
    embedder = PrecomputedEmbedder.from_npz(str(fdir / "embeddings.npz"), meta["embed_model_id"])
    index = build_index(
        settings,
        embedder=embedder,
        database_url=settings.database_url,
        docs=[to_doc(v) for v in vacancies],
    )
    stats = DemoStats(vacancies=len(vacancies), extracted=summary.ok, chunks=index.chunks)
    log.info("demo_loaded", **stats.__dict__)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--force", action="store_true", help="replace existing vacancies")
    args = parser.parse_args()
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    try:
        load_demo(s, force=args.force)
    except DemoRefusedError as exc:
        log.error("demo_refused", reason=str(exc))
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
