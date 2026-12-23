"""LLM structured extraction: core.vacancies → core.extractions (+ llm_calls, extraction_skills).

    python -m jobpulse.extraction.extractor --limit 50
    python -m jobpulse.extraction.extractor --prompt extract_v2          # re-extraction backfill
    python -m jobpulse.extraction.extractor --provider rules             # keyword baseline

Reproducible and idempotent:
* cache key = (content_hash, prompt_version, model_id). An ok row for the same key — for this
  vacancy or a duplicate with identical text — means no provider call (logged as cache_hit);
* temperature 0 + fixed seed;
* rows are append-only: a new prompt/model version writes new rows; only failed/invalid rows
  for the same key may be retried in place, an ok row is never overwritten.
Invalid JSON / schema violations get a "repair" turn with the validation error, up to
LLM_MAX_ATTEMPTS calls in total. Network/provider errors are retried inside the provider, then the
row is marked failed (and retried on the next run).
"""

from __future__ import annotations

import argparse
import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from jobpulse.config import Settings, get_settings
from jobpulse.evaluation.labels import read_labels
from jobpulse.extraction.prompts import Prompt, load_prompt
from jobpulse.extraction.providers.base import LLMError, LLMProvider, LLMResult, Message
from jobpulse.extraction.schema import VacancyExtractionV1, json_schema
from jobpulse.extraction.taxonomy import Taxonomy, load_taxonomy, normalize_key
from jobpulse.logging import bind_context, configure_logging, get_logger
from jobpulse.obs.tracing import Tracer, get_tracer

log = get_logger(__name__)


# --------------------------------------------------------------------------------------------
# providers
# --------------------------------------------------------------------------------------------
def build_provider(settings: Settings, taxonomy: Taxonomy | None = None) -> LLMProvider:
    if settings.llm_provider == "ollama":
        from jobpulse.extraction.providers.ollama import OllamaProvider

        return OllamaProvider(
            settings.llm_model,
            settings.ollama_base_url,
            timeout_s=settings.llm_timeout_s,
            num_ctx=settings.ollama_num_ctx,
        )
    if settings.llm_provider == "gemini":
        from jobpulse.extraction.providers.gemini import GeminiProvider

        if settings.gemini_api_key is None:
            raise LLMError("LLM_PROVIDER=gemini needs GEMINI_API_KEY")
        return GeminiProvider(
            settings.llm_model, settings.gemini_api_key.get_secret_value(), rpm=settings.gemini_rpm
        )
    if settings.llm_provider == "rules":
        from jobpulse.extraction.providers.rules import RulesProvider

        return RulesProvider(
            taxonomy or load_taxonomy(settings.taxonomy_path, settings.taxonomy_fuzzy_threshold)
        )
    raise LLMError("LLM_PROVIDER=fake is for tests; pass a FakeProvider explicitly")


def prompt_version_for(provider: LLMProvider, prompt: Prompt) -> str:
    """Version stored on rows. Providers with their own versioning (the rules baseline) are
    first bound to the prompt in use, so extract_v2 selects rules_v2."""
    bind = getattr(provider, "bind_prompt", None)
    if callable(bind):
        bind(prompt.name)
    override = getattr(provider, "prompt_version_override", None)
    return str(override) if override else prompt.version


def estimate_cost_usd(settings: Settings, provider: str, result: LLMResult) -> float | None:
    """0 for local models; list-price estimate for API providers if prices are configured."""
    if provider in ("ollama", "rules", "fake"):
        return 0.0
    if settings.llm_price_input_per_mtok is None or settings.llm_price_output_per_mtok is None:
        return None
    return (
        result.input_tokens * settings.llm_price_input_per_mtok
        + result.output_tokens * settings.llm_price_output_per_mtok
    ) / 1_000_000


# --------------------------------------------------------------------------------------------
# one vacancy
# --------------------------------------------------------------------------------------------
@dataclass
class VacancyInput:
    vacancy_id: str
    content_hash: str
    title: str
    company: str | None
    text: str


@dataclass
class CallLog:
    attempt: int
    status: str  # ok | invalid | error
    result: LLMResult | None
    error: str | None = None


@dataclass
class Outcome:
    vacancy: VacancyInput
    status: str  # ok | invalid | failed
    payload: dict[str, Any] | None
    attempts: int
    error: str | None
    calls: list[CallLog] = field(default_factory=list)
    trace_id: str | None = None


def vacancy_text(row: dict[str, Any]) -> str:
    """Description plus structured facts the source gave us (DOU puts salary in the title)."""
    hints = []
    if row.get("location_raw"):
        hints.append(f"Location: {row['location_raw']}")
    lo, hi = row.get("source_salary_min"), row.get("source_salary_max")
    if lo or hi:
        rng = f"{int(lo) if lo else ''}–{int(hi) if hi else ''}"
        hints.append(
            f"Listed salary: {rng} {row.get('source_salary_currency') or ''} "
            f"per {row.get('source_salary_period') or 'unknown period'}".strip()
        )
    head = "\n".join(hints)
    return f"{head}\n\n{row['description_clean']}" if head else str(row["description_clean"])


def _validation_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'answer'}: {e['msg']}" for e in exc.errors()
        )[:800]
    return str(exc)[:800]


async def extract_one(
    provider: LLMProvider,
    prompt: Prompt,
    vac: VacancyInput,
    *,
    schema: dict[str, Any],
    max_attempts: int,
    seed: int,
    tracer: Tracer | None = None,
    prompt_version: str | None = None,
) -> Outcome:
    """Call → validate → repair turn(s); one trace per vacancy, one generation per attempt."""
    tr = tracer or Tracer(None)
    meta = {
        "vacancy_id": vac.vacancy_id,
        "content_hash": vac.content_hash,
        "prompt_version": prompt_version or prompt.version,
        "model_id": provider.model_id,
        "provider": provider.name,
    }
    with tr.span("extract_vacancy", input={"title": vac.title}, metadata=meta) as root:
        out = await _attempts(
            provider, prompt, vac, schema=schema, max_attempts=max_attempts, seed=seed, tracer=tr
        )
        out.trace_id = root.trace_id
        root.update(
            output={"status": out.status, "attempts": out.attempts, "error": out.error},
            metadata={"skills": len((out.payload or {}).get("skills", []))},
        )
    return out


async def _attempts(
    provider: LLMProvider,
    prompt: Prompt,
    vac: VacancyInput,
    *,
    schema: dict[str, Any],
    max_attempts: int,
    seed: int,
    tracer: Tracer,
) -> Outcome:
    messages: list[Message] = prompt.render(title=vac.title, company=vac.company, text=vac.text)
    calls: list[CallLog] = []
    last_error = ""
    for attempt in range(1, max_attempts + 1):
        with tracer.span(
            f"generate_attempt_{attempt}",
            as_type="generation",
            model=provider.model_id,
            input=messages,
            metadata={"attempt": attempt, "seed": seed},
        ) as gen:
            try:
                result = await provider.generate_structured(
                    messages, schema, temperature=0.0, seed=seed
                )
            except LLMError as exc:
                gen.update(level="ERROR", status_message=str(exc)[:300])
                calls.append(CallLog(attempt, "error", None, str(exc)[:500]))
                return Outcome(vac, "failed", None, attempt, str(exc)[:500], calls)
            gen.update(
                output=result.text,
                usage_details={"input": result.input_tokens, "output": result.output_tokens},
            )
            try:
                parsed = VacancyExtractionV1.model_validate_json(result.text)
            except (ValidationError, ValueError) as exc:
                last_error = _validation_message(exc)
                gen.update(level="WARNING", status_message=last_error[:300])
                calls.append(CallLog(attempt, "invalid", result, last_error))
                messages = [
                    *messages,
                    {"role": "assistant", "content": result.text[:4000]},
                    {
                        "role": "user",
                        "content": "Your answer did not pass validation: "
                        f"{last_error}\nReturn the corrected JSON only.",
                    },
                ]
                continue
        calls.append(CallLog(attempt, "ok", result))
        return Outcome(vac, "ok", parsed.model_dump(mode="json"), attempt, None, calls)
    return Outcome(vac, "invalid", None, max_attempts, last_error, calls)


# --------------------------------------------------------------------------------------------
# database IO
# --------------------------------------------------------------------------------------------
SELECT_VACANCIES = """
SELECT v.vacancy_id, v.content_hash, v.title, v.company, v.location_raw, v.description_clean,
       v.source_salary_min, v.source_salary_max, v.source_salary_currency, v.source_salary_period,
       e.status AS existing_status
FROM core.vacancies v
LEFT JOIN core.extractions e
  ON e.vacancy_id = v.vacancy_id AND e.content_hash = v.content_hash
 AND e.prompt_version = %(pv)s AND e.model_id = %(model)s
WHERE v.archived_at IS NULL
  AND (%(all)s OR v.is_canonical)
  AND (%(since)s::timestamptz IS NULL OR v.published_at >= %(since)s)
  AND (%(until)s::timestamptz IS NULL OR v.published_at < %(until)s)
  AND (%(ids)s::text[] IS NULL OR v.vacancy_id = ANY(%(ids)s))
ORDER BY v.published_at DESC, v.vacancy_id
"""

UPSERT_EXTRACTION = """
INSERT INTO core.extractions AS e
    (vacancy_id, content_hash, prompt_version, model_id, provider, payload, status, attempts, error)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (vacancy_id, content_hash, prompt_version, model_id) DO UPDATE SET
    payload = EXCLUDED.payload, status = EXCLUDED.status, attempts = e.attempts + EXCLUDED.attempts,
    error = EXCLUDED.error, extracted_at = now()
WHERE e.status <> 'ok'
"""

INSERT_CALL = """
INSERT INTO core.llm_calls (call_id, vacancy_id, purpose, provider, model_id, prompt_version,
    attempt, status, input_tokens, output_tokens, latency_ms, est_cost_usd, cache_hit, error,
    trace_id, run_id)
VALUES (%s, %s, 'extract', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


@dataclass
class ExtractionStats:
    selected: int = 0
    cache_hits: int = 0
    ok: int = 0
    invalid: int = 0
    failed: int = 0
    provider_calls: int = 0
    skipped_invalid: int = 0


def _write_outcome(
    conn: psycopg.Connection[Any],
    out: Outcome,
    *,
    provider: LLMProvider,
    pv: str,
    settings: Settings,
    run_id: str,
) -> None:
    v = out.vacancy
    conn.execute(
        UPSERT_EXTRACTION,
        (
            v.vacancy_id,
            v.content_hash,
            pv,
            provider.model_id,
            provider.name,
            Jsonb(out.payload) if out.payload is not None else None,
            out.status,
            out.attempts,
            out.error,
        ),
    )
    for c in out.calls:
        r = c.result
        conn.execute(
            INSERT_CALL,
            (
                uuid.uuid4(),
                v.vacancy_id,
                provider.name,
                provider.model_id,
                pv,
                c.attempt,
                c.status,
                r.input_tokens if r else 0,
                r.output_tokens if r else 0,
                r.latency_ms if r else 0,
                estimate_cost_usd(settings, provider.name, r) if r else None,
                False,
                c.error,
                out.trace_id,
                run_id,
            ),
        )


def _log_cache_hit(
    conn: psycopg.Connection[Any], vid: str, provider: LLMProvider, pv: str, run_id: str
) -> None:
    conn.execute(
        INSERT_CALL,
        (uuid.uuid4(), vid, provider.name, provider.model_id, pv, 0, "cache_hit",
         0, 0, 0, 0.0, True, None, None, run_id),
    )  # fmt: skip


def renormalize_skills(conn: psycopg.Connection[Any], taxonomy: Taxonomy) -> int:
    """Rebuild extraction_skills + skill_unmapped from ok payloads (no LLM calls, idempotent)."""
    rows = conn.execute(
        """SELECT e.vacancy_id, e.content_hash, e.prompt_version, e.model_id, e.payload,
                  e.extracted_at
           FROM core.extractions e WHERE e.status = 'ok'"""
    ).fetchall()
    skill_rows = []
    unmapped: dict[str, dict[str, Any]] = {}
    for vid, ch, pv, model, payload, extracted_at in rows:
        seen: set[str] = set()
        for raw in payload.get("skills", []):
            if raw in seen:
                continue
            seen.add(raw)
            m = taxonomy.match(raw)
            skill_rows.append((vid, ch, pv, model, raw, m.skill_id, m.method, m.score))
            if m.skill_id is None:
                key = normalize_key(raw)
                u = unmapped.setdefault(
                    key, {"example": raw, "v": set(), "first": extracted_at, "last": extracted_at}
                )
                u["v"].add(vid)
                u["first"] = min(u["first"], extracted_at)
                u["last"] = max(u["last"], extracted_at)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM core.extraction_skills")
        cur.executemany(
            """INSERT INTO core.extraction_skills VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            skill_rows,
        )
        cur.execute("DELETE FROM core.skill_unmapped")
        cur.executemany(
            "INSERT INTO core.skill_unmapped VALUES (%s, %s, %s, %s, %s)",
            [(k, u["example"], len(u["v"]), u["first"], u["last"]) for k, u in unmapped.items()],
        )
    return len(skill_rows)


async def run_extraction(
    *,
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    prompt_name: str | None = None,
    limit: int | None = None,
    include_duplicates: bool = False,
    retry_invalid: bool = False,
    since: datetime | None = None,
    until: datetime | None = None,
    vacancy_ids: list[str] | None = None,
    database_url: str | None = None,
) -> ExtractionStats:
    settings = settings or get_settings()
    url = database_url or settings.database_url
    taxonomy = load_taxonomy(settings.taxonomy_path, settings.taxonomy_fuzzy_threshold)
    own_provider = provider is None
    provider = provider or build_provider(settings, taxonomy)
    prompt = load_prompt(prompt_name or settings.extract_prompt)
    pv = prompt_version_for(provider, prompt)
    run_id = str(uuid.uuid4())
    bind_context(run_id=run_id, prompt_version=pv, model_id=provider.model_id)
    tracer = get_tracer()
    schema = json_schema()
    stats = ExtractionStats()
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    SELECT_VACANCIES,
                    {"pv": pv, "model": provider.model_id, "all": include_duplicates,
                     "since": since, "until": until, "ids": vacancy_ids},
                )  # fmt: skip
                candidates = cur.fetchall()
            todo: list[VacancyInput] = []
            for row in candidates:
                status = row["existing_status"]
                if status == "ok":
                    stats.cache_hits += 1
                    _log_cache_hit(conn, row["vacancy_id"], provider, pv, run_id)
                    continue
                if status == "invalid" and not retry_invalid:
                    stats.skipped_invalid += 1
                    continue
                # Same text already extracted for a duplicate vacancy → copy, no provider call.
                cached = conn.execute(
                    """SELECT payload FROM core.extractions WHERE content_hash = %s
                       AND prompt_version = %s AND model_id = %s AND status = 'ok' LIMIT 1""",
                    (row["content_hash"], pv, provider.model_id),
                ).fetchone()
                vac = VacancyInput(
                    row["vacancy_id"], row["content_hash"], row["title"], row["company"],
                    vacancy_text(row),
                )  # fmt: skip
                if cached is not None:
                    stats.cache_hits += 1
                    _write_outcome(
                        conn, Outcome(vac, "ok", cached[0], 0, None), provider=provider, pv=pv,
                        settings=settings, run_id=run_id,
                    )  # fmt: skip
                    _log_cache_hit(conn, vac.vacancy_id, provider, pv, run_id)
                    continue
                todo.append(vac)
            if limit is not None:
                todo = todo[:limit]
            stats.selected = len(candidates)

            sem = asyncio.Semaphore(settings.llm_concurrency)

            async def guarded(v: VacancyInput) -> Outcome:
                async with sem:
                    return await extract_one(
                        provider, prompt, v, schema=schema,
                        max_attempts=settings.llm_max_attempts, seed=settings.llm_seed,
                        tracer=tracer, prompt_version=pv,
                    )  # fmt: skip

            for fut in asyncio.as_completed([guarded(v) for v in todo]):
                out = await fut
                stats.provider_calls += sum(1 for c in out.calls if c.result is not None)
                setattr(stats, out.status, getattr(stats, out.status) + 1)
                _write_outcome(
                    conn, out, provider=provider, pv=pv, settings=settings, run_id=run_id
                )
                log.info(
                    "extraction",
                    vacancy_id=out.vacancy.vacancy_id,
                    status=out.status,
                    attempts=out.attempts,
                    error=out.error,
                )
            n_skills = renormalize_skills(conn, taxonomy)
    finally:
        if own_provider:
            await provider.aclose()
        tracer.flush()
    log.info("extraction_done", skills_rows=n_skills, **stats.__dict__)
    return stats


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Structured extraction of vacancies")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--prompt", help="prompt file stem, e.g. extract_v2 (default: current)")
    parser.add_argument("--provider", choices=["ollama", "gemini", "rules"])
    parser.add_argument("--model", help="model id for the provider, e.g. qwen2.5:7b-instruct")
    parser.add_argument("--all", action="store_true", help="also extract non-canonical duplicates")
    parser.add_argument("--retry-invalid", action="store_true")
    parser.add_argument(
        "--labelled", action="store_true", help="only the golden set: a cheap prompt/model trial"
    )
    parser.add_argument("--since", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    parser.add_argument("--until", type=lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC))
    args = parser.parse_args(argv)
    settings = get_settings()
    overrides: dict[str, Any] = {}
    if args.provider:
        overrides["llm_provider"] = args.provider
    if args.model:
        overrides["llm_model"] = args.model
    if overrides:
        settings = settings.model_copy(update=overrides)
    configure_logging(settings.log_level, json=settings.log_json)
    asyncio.run(
        run_extraction(
            settings=settings,
            prompt_name=args.prompt if args.prompt not in (None, "current") else None,
            limit=args.limit,
            include_duplicates=args.all
            or args.labelled,  # a labelled item may lose canonical status
            retry_invalid=args.retry_invalid,
            since=args.since,
            until=args.until,
            vacancy_ids=[i["vacancy_id"] for i in read_labels()] if args.labelled else None,
        )
    )


if __name__ == "__main__":
    main()
