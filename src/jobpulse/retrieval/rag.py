"""Grounded answers: hybrid retrieval + mart statistics → answer with [n] / [S1] citations.

    python -m jobpulse.retrieval.rag "Which skills should a junior data engineer learn for remote EU roles?"

Pipeline: embed question → hybrid top-k chunks → numbered sources [1]..[n] → statistics block
[S1] from the dbt marts when the question asks for counts/demand → answer → citation post-check.

Why a statistics block: retrieval returns ~8 examples, it cannot count. "Which skills are most in
demand" is an aggregate over hundreds of rows — the marts compute it exactly, the model only
phrases it and cites [S1] (mart name + window).

Answerers:
- LLM (LLM_PROVIDER=ollama|gemini): prompt answer_v2, temperature 0.
- extractive (any other provider, i.e. no LLM running): a deterministic template that states
  the [S1] numbers and quotes the best-matching sentence of each source. It is labelled
  `extractive_v1` everywhere, never presented as a model answer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import psycopg
from psycopg.rows import dict_row

from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.chunking import CHUNKER_VERSION
from jobpulse.embeddings.embedder import Embedder, build_embedder
from jobpulse.extraction.prompts import Prompt, load_prompt
from jobpulse.extraction.providers.base import LLMError, LLMProvider
from jobpulse.logging import bind_context, configure_logging, get_logger
from jobpulse.obs.tracing import Tracer, get_tracer
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.fulltext import query_terms
from jobpulse.retrieval.hybrid import Hit, search

log = get_logger(__name__)

PROMPT_PACKAGE = "jobpulse.retrieval.prompts"
EXTRACTIVE_MODEL_ID = "extractive_v1"
SNIPPET_CHARS = 300  # public artifacts never carry more than 300 chars of source text
CONTEXT_CHARS = 900  # per source in the prompt
STATS_WINDOW_DAYS = 28
SMALL_SAMPLE = 20

NOT_ENOUGH = {
    "en": "Not enough data in the indexed vacancies.",
    "uk": "Недостатньо даних у проіндексованих вакансіях.",
    "ru": "Недостаточно данных в проиндексированных вакансиях.",
}

LANGUAGE_NAMES = {"en": "English", "uk": "Ukrainian", "ru": "Russian"}

_CITATION = re.compile(r"\[(S\d+|\d+)\]")
_CITED_AFTER_STOP = re.compile(r"([.!?])[ \t]*(\[(?:S\d+|\d+)\](?:[ \t]*\[(?:S\d+|\d+)\])*)")
_PERCENT = re.compile(r"\d+(?:[.,]\d+)? ?%")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

_REGION_HINTS = (
    ("EU_REMOTE", re.compile(r"\b(eu|europe\w*|європ\w*|европ\w*|eur?opa\w*)\b", re.I)),
    (
        "UA",
        re.compile(r"\b(ukrain\w*|україн\w*|украин\w*|kyiv|київ\w*|киев\w*|lviv|львів\w*)\b", re.I),
    ),
)
_SENIORITY_HINTS = (
    (
        "junior",
        re.compile(
            r"\b(junior|entry|intern\w*|trainee|джун\w*|стаж\w*|початків\w*|начинающ\w*)", re.I
        ),
    ),
    ("middle", re.compile(r"\b(middle|mid-level|мідл\w*|мидл\w*)", re.I)),
    ("senior", re.compile(r"\b(senior|сеньйор\w*|синьйор\w*|сеньор\w*|синьор\w*)", re.I)),
    ("lead", re.compile(r"\b(lead|principal|тімлід\w*|тимлид\w*|лід\b|лид\b)", re.I)),
)
_AGGREGATE_HINT = re.compile(
    r"(skill|learn|demand|most|popular|how many|share|trend|stack|tools|"
    r"навич|вчити|вивчи|попит|найбільш|популяр|скільки|частк|тренд|стек|інструмент|"
    r"навык|учить|изучи|спрос|чаще|популяр|сколько|дол[яи]|тренд|стек|инструмент)",
    re.I,
)


# --------------------------------------------------------------------------------------------
# data classes
# --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Source:
    n: int
    chunk_id: str
    vacancy_id: str
    title: str
    company: str | None
    url: str
    source: str
    region: str
    published_at: datetime
    section: str
    text: str
    score: float
    ft_rank: int | None
    vec_rank: int | None

    @property
    def snippet(self) -> str:
        return _snippet(self.text, SNIPPET_CHARS)

    def citation(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "vacancy_id": self.vacancy_id,
            "title": self.title,
            "company": self.company,
            "url": self.url,
            "source": self.source,
            "published_at": self.published_at.date().isoformat(),
            "snippet": self.snippet,
        }


@dataclass(frozen=True)
class SkillCount:
    skill: str
    n: int
    share: float


@dataclass(frozen=True)
class Stats:
    label: str
    tables: str
    window_start: date
    window_end: date
    region: str | None
    seniority: str | None
    n_vacancies: int
    top_skills: list[SkillCount]
    baseline_n: int | None = None  # same window/region without the seniority filter
    baseline_top: list[SkillCount] = field(default_factory=list)

    @property
    def small_sample(self) -> bool:
        return self.n_vacancies < SMALL_SAMPLE

    def render(self) -> str:
        scope = f"region={self.region or 'all'}, seniority={self.seniority or 'all'}"
        lines = [
            f"[{self.label}] {self.tables}; vacancies published {self.window_start}..{self.window_end}; {scope}",
            f"Matching vacancies: {self.n_vacancies}"
            + (f" (small sample, fewer than {SMALL_SAMPLE})" if self.small_sample else ""),
            "Top skills (vacancies mentioning the skill, share of matching vacancies): "
            + (_fmt_skills(self.top_skills) or "none"),
        ]
        if self.baseline_n is not None:
            lines.append(
                f"Same region and window, all seniorities: {self.baseline_n} vacancies; top skills: "
                + (_fmt_skills(self.baseline_top) or "none")
            )
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["window_start"] = self.window_start.isoformat()
        d["window_end"] = self.window_end.isoformat()
        d["small_sample"] = self.small_sample
        return d


@dataclass(frozen=True)
class CitationCheck:
    cited_sources: list[int]
    cited_stats: bool
    invalid: list[str]
    uncited_sentences: int

    @property
    def grounded(self) -> bool:
        return not self.invalid and (bool(self.cited_sources) or self.cited_stats)


@dataclass
class Answer:
    question: str
    answer: str
    citations: list[dict[str, Any]]
    stats: dict[str, Any] | None
    citation_check: dict[str, Any]
    retrieval: list[dict[str, Any]]
    provider: str
    model_id: str
    prompt_version: str
    embed_model_id: str
    latency_ms: int
    input_tokens: int
    output_tokens: int
    trace_id: str | None = None


# --------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------
def _fmt_skills(skills: list[SkillCount]) -> str:
    return ", ".join(f"{s.skill} {s.n} ({s.share:.0%})" for s in skills)


def _snippet(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def detect_language(text: str) -> str:
    if re.search(r"[іїєґІЇЄҐ]", text):
        return "uk"
    if re.search(r"[а-яА-ЯёЁ]", text):
        return "ru"
    return "en"


def detect_scope(question: str) -> tuple[str | None, str | None]:
    """(region, seniority) mentioned in the question — used to scope the statistics block."""
    region = next((r for r, rx in _REGION_HINTS if rx.search(question)), None)
    seniority = next((s for s, rx in _SENIORITY_HINTS if rx.search(question)), None)
    return region, seniority


def wants_statistics(question: str) -> bool:
    return bool(_AGGREGATE_HINT.search(question))


def is_refusal(answer: str) -> bool:
    """The agreed "not enough data" phrase, also when the model decorates it with a citation."""
    bare = _CITATION.sub("", answer).strip().rstrip(". ")
    return bare in {v.rstrip(".") for v in NOT_ENOUGH.values()}


def claim_sentences(answer: str) -> list[str]:
    """Sentences that should carry a citation: not headings, fragments or the refusal phrase.

    A citation written after the full stop ("Needs dbt. [1]") belongs to that sentence."""
    answer = _CITED_AFTER_STOP.sub(r" \2\1", answer)
    parts = (x.strip() for x in _SENTENCE.split(answer))
    return [s for s in parts if len(s) >= 12 and not s.endswith(":") and not is_refusal(s)]


def check_citations(
    answer: str, n_sources: int, stats_labels: set[str]
) -> tuple[str, CitationCheck]:
    """Strip citations that point at nothing; count sentences without any citation."""
    valid_sources: set[int] = set()
    cited_stats = False
    invalid: list[str] = []

    def keep(m: re.Match[str]) -> str:
        nonlocal cited_stats
        ref = m.group(1)
        if ref.startswith("S"):
            if ref in stats_labels:
                cited_stats = True
                return m.group(0)
        elif 1 <= int(ref) <= n_sources:
            valid_sources.add(int(ref))
            return m.group(0)
        invalid.append(m.group(0))
        return ""

    cleaned = _CITATION.sub(keep, answer)
    cleaned = re.sub(r"[ \t]+([.,;:])", r"\1", cleaned).strip()
    uncited = sum(1 for s in claim_sentences(cleaned) if not _CITATION.search(s))
    return cleaned, CitationCheck(sorted(valid_sources), cited_stats, invalid, uncited)


def statistic_errors(answer: str, stats: Stats, context: str = "") -> list[str]:
    """Percentages the [S1] block does not support: unknown ones and ones given to another skill.

    Found on a real answer: "Python (64%)" where 64 was the number of vacancies and the share was
    80%. A percentage that is quoted from a vacancy text (`context`) is fine."""
    skills = [*stats.top_skills, *stats.baseline_top]
    quoted = {p.replace(" ", "") for p in _PERCENT.findall(context)}
    known = {f"{s.share:.0%}" for s in skills} | quoted
    errors = [p for p in _PERCENT.findall(answer) if p.replace(" ", "") not in known]
    for name in {s.skill for s in skills}:
        shares = {f"{s.share:.0%}" for s in skills if s.skill == name} | quoted
        said = re.search(rf"(?<!\w){re.escape(name)}(?!\w)[^,;.%\n]{{0,30}}?(\d+ ?%)", answer)
        if said and said.group(1).replace(" ", "") not in shares:
            errors.append(f"{name} {said.group(1)}")
    return errors


# --------------------------------------------------------------------------------------------
# context
# --------------------------------------------------------------------------------------------
SOURCES_SQL = """
SELECT c.chunk_id, c.vacancy_id, c.section, c.text, v.title, v.company, v.source_url, v.source,
       v.region, v.published_at
FROM core.chunks c JOIN core.vacancies v ON v.vacancy_id = c.vacancy_id
WHERE c.chunk_id = ANY(%s)
"""


def load_sources(conn: psycopg.Connection[Any], hits: list[Hit]) -> list[Source]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = {r["chunk_id"]: r for r in cur.execute(SOURCES_SQL, ([h.chunk_id for h in hits],))}
    out: list[Source] = []
    for hit in hits:
        r = rows.get(hit.chunk_id)
        if r is None:
            continue
        out.append(
            Source(
                len(out) + 1,
                hit.chunk_id,
                hit.vacancy_id,
                r["title"],
                r["company"],
                r["source_url"],
                r["source"],
                r["region"],
                r["published_at"],
                r["section"],
                r["text"],
                hit.score,
                hit.ft_rank,
                hit.vec_rank,
            )
        )
    return out


_EXCERPTS_TAG = re.compile(r"</?\s*excerpts\s*>", re.IGNORECASE)


def render_sources(sources: list[Source]) -> str:
    """Excerpts are untrusted text: our <excerpts> delimiter is removed from them."""
    blocks = []
    for s in sources:
        head = f"[{s.n}] {s.title} — {s.company or 'company n/a'} | {s.region} | {s.published_at.date()} | {s.url}"
        blocks.append(f"{head}\n{_snippet(s.text, CONTEXT_CHARS)}")
    text = "\n\n".join(blocks) if blocks else "(no matching vacancies)"
    return _EXCERPTS_TAG.sub("", text)


SCOPE_CTE = """
WITH scope AS (
    SELECT f.vacancy_id
    FROM analytics.fct_vacancy f
    WHERE f.published_at >= %(start)s AND f.published_at < %(end)s::date + 1
      AND (%(region)s::text IS NULL OR f.region = %(region)s::text)
      AND (%(seniority)s::text IS NULL
           OR (%(seniority)s::text = 'junior' AND f.is_junior_friendly)
           OR f.seniority = %(seniority)s::text)
)
"""
COUNT_SQL = SCOPE_CTE + "SELECT count(*) FROM scope"  # noqa: S608 (constant SQL)
TOP_SKILLS_SQL = (
    SCOPE_CTE
    + """
SELECT d.canonical_name, count(DISTINCT s.vacancy_id) AS n
FROM scope
JOIN analytics.int_vacancy_skills s ON s.vacancy_id = scope.vacancy_id
JOIN analytics.dim_skill d ON d.skill_id = s.skill_id
GROUP BY d.canonical_name
ORDER BY n DESC, d.canonical_name
LIMIT 10
"""
)


def _top_skills(
    conn: psycopg.Connection[Any], start: date, end: date, region: str | None, seniority: str | None
) -> tuple[int, list[SkillCount]]:
    params = {"start": start, "end": end, "region": region, "seniority": seniority}
    row = conn.execute(COUNT_SQL.encode(), params).fetchone()
    total = int(row[0]) if row else 0
    if total == 0:
        return 0, []
    rows = conn.execute(TOP_SKILLS_SQL.encode(), params).fetchall()
    return total, [SkillCount(r[0], int(r[1]), int(r[1]) / total) for r in rows]


def build_stats(
    conn: psycopg.Connection[Any],
    region: str | None,
    seniority: str | None,
    *,
    today: date | None = None,
) -> Stats | None:
    """Skill demand from the marts for the question's scope; None if the marts are not built."""
    exists = conn.execute("SELECT to_regclass('analytics.fct_vacancy') IS NOT NULL").fetchone()
    if not exists or not exists[0]:
        return None
    latest = conn.execute("SELECT max(published_at)::date FROM analytics.fct_vacancy").fetchone()
    end = (latest[0] if latest and latest[0] else None) or today or date.today()
    start = end - timedelta(days=STATS_WINDOW_DAYS - 1)
    n, top = _top_skills(conn, start, end, region, seniority)
    baseline_n: int | None = None
    baseline_top: list[SkillCount] = []
    if seniority is not None and n < SMALL_SAMPLE:
        baseline_n, baseline_top = _top_skills(conn, start, end, region, None)
    return Stats(
        label="S1",
        tables="analytics.fct_vacancy × analytics.int_vacancy_skills × analytics.dim_skill",
        window_start=start,
        window_end=end,
        region=region,
        seniority="junior-friendly" if seniority == "junior" else seniority,
        n_vacancies=n,
        top_skills=top,
        baseline_n=baseline_n,
        baseline_top=baseline_top[:5],
    )


# --------------------------------------------------------------------------------------------
# answerers
# --------------------------------------------------------------------------------------------
def extractive_answer(question: str, sources: list[Source], stats: Stats | None) -> str:
    """Deterministic answer without an LLM: [S1] numbers + best-matching sentence per source."""
    lang = detect_language(question)
    if not sources and (stats is None or stats.n_vacancies == 0):
        return NOT_ENOUGH[lang]
    words = {
        "en": (
            "Most frequent skills in {n} matching vacancies ({a}..{b})",
            "small sample",
            "Examples",
        ),
        "uk": (
            "Найчастіші навички у {n} відповідних вакансіях ({a}..{b})",
            "мала вибірка",
            "Приклади",
        ),
        "ru": (
            "Самые частые навыки в {n} подходящих вакансиях ({a}..{b})",
            "малая выборка",
            "Примеры",
        ),
    }[lang]
    parts: list[str] = []
    if stats is not None and stats.top_skills:
        head = words[0].format(n=stats.n_vacancies, a=stats.window_start, b=stats.window_end)
        note = f", {words[1]}" if stats.small_sample else ""
        parts.append(f"{head}{note}: {_fmt_skills(stats.top_skills[:6])} [S1].")
    terms = set(query_terms(question))
    seen: set[str] = set()
    examples: list[str] = []
    for s in sources:
        if s.vacancy_id in seen:
            continue
        seen.add(s.vacancy_id)
        sentences = [
            x.strip().removeprefix("- ")
            for x in _SENTENCE.split(s.text)
            if len(x.strip()) > 20 and not x.strip().startswith("Role:")
        ] or [s.text]
        best = max(sentences, key=lambda x: (len(terms & set(query_terms(x))), -len(x)))
        examples.append(f"- {s.title} — {s.company or 'n/a'}: {_snippet(best, 200)} [{s.n}]")
        if len(examples) == 5:
            break
    if examples:
        parts.append(f"{words[2]}:\n" + "\n".join(examples))
    return "\n".join(parts) if parts else NOT_ENOUGH[lang]


def render_messages(
    prompt: Prompt, question: str, sources: list[Source], stats: Stats | None
) -> list[Any]:
    """Fill the prompt. Language and refusal phrase are decided here, not by the model: a small
    model told to "answer in the language of the question" drifts (docs/evaluation.md)."""
    lang = detect_language(question)

    def fixed(text: str) -> str:
        return text.replace("{language}", LANGUAGE_NAMES[lang]).replace(
            "{refusal}", NOT_ENOUGH[lang]
        )

    user = (
        fixed(prompt.user_template)
        .replace("{question}", question)
        .replace("{stats}", stats.render() if stats else "(none)")
        .replace("{sources}", render_sources(sources))
    )
    return [{"role": "system", "content": fixed(prompt.system)}, {"role": "user", "content": user}]


def log_call(
    conn: psycopg.Connection[Any],
    *,
    purpose: str,
    provider: str,
    model_id: str,
    prompt_version: str | None,
    status: str,
    latency_ms: int,
    input_tokens: int = 0,
    output_tokens: int = 0,
    error: str | None = None,
    run_id: str | None = None,
    trace_id: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO core.llm_calls (call_id, purpose, provider, model_id, prompt_version, status,
                                       input_tokens, output_tokens, latency_ms, est_cost_usd,
                                       error, run_id, trace_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s)""",
        (
            str(uuid.uuid4()),
            purpose,
            provider,
            model_id,
            prompt_version,
            status,
            input_tokens,
            output_tokens,
            latency_ms,
            error,
            run_id,
            trace_id,
        ),
    )


def ask(
    question: str,
    *,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    provider: LLMProvider | None = None,
    filters: Filters | None = None,
    database_url: str | None = None,
    run_id: str | None = None,
    tracer: Tracer | None = None,
    guard_statistics: bool = True,
) -> Answer:
    """Retrieve → (stats) → generate → check citations; one Langfuse trace per call if enabled.

    When the marts answer the question but the model refuses or misquotes them, the model's text is
    dropped for the deterministic template (`guard_statistics`; the evaluation turns it off to
    score the model itself).

    With tracing on, hybrid retrieval runs the step-by-step engine so the trace shows
    retrieve_fulltext / retrieve_vector / rrf_fuse separately; it returns the same hits as the
    single-query SQL engine (tests/integration/test_retrieval.py proves it).
    """
    s = settings or get_settings()
    tr = tracer or get_tracer()
    started = time.perf_counter()
    emb = embedder or build_embedder(
        s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
    )
    if provider is None and s.llm_provider in ("ollama", "gemini"):
        from jobpulse.extraction.extractor import build_provider

        provider = build_provider(s)
    prompt = load_prompt(s.answer_prompt, PROMPT_PACKAGE)
    meta = {
        "embed_model_id": emb.model_id,
        "chunker_version": CHUNKER_VERSION,
        "answer_prompt": prompt.version if provider is not None else EXTRACTIVE_MODEL_ID,
        "filters": asdict(filters) if filters is not None else None,
        "run_id": run_id,
    }

    with (
        tr.span("rag_request", input={"question": question}, metadata=meta) as root,
        psycopg.connect(database_url or s.database_url) as conn,
    ):
        trace_id = root.trace_id
        t = time.perf_counter()
        with tr.span("embed_query", as_type="embedding", model=emb.model_id):
            qv = emb.embed_query([question])[0]
        log_call(
            conn,
            purpose="embed",
            provider=s.embed_provider,
            model_id=emb.model_id,
            prompt_version=None,
            status="ok",
            run_id=run_id,
            trace_id=trace_id,
            latency_ms=round((time.perf_counter() - t) * 1000),
        )
        hits = search(
            conn,
            question,
            qv,
            emb.model_id,
            mode="hybrid",
            k=s.rrf_k,
            candidates=s.retrieval_candidates,
            max_per_vacancy=s.max_chunks_per_vacancy,
            top_k=s.rag_top_k,
            ef_search=s.hnsw_ef_search,
            filters=filters,
            engine="python" if tr.enabled else "sql",
            tracer=tr,
        )
        sources = load_sources(conn, hits)
        stats: Stats | None = None
        if wants_statistics(question):
            with tr.span("fetch_stats", as_type="tool") as sp:
                region, seniority = detect_scope(question)
                if filters is not None:
                    region = filters.region or region
                    seniority = filters.seniority or seniority
                stats = build_stats(conn, region, seniority)
                sp.update(
                    output={"n_vacancies": stats.n_vacancies if stats else 0, "found": bool(stats)}
                )

        in_tok = out_tok = 0
        if provider is None:
            provider_name, model_id, version = (
                "extractive",
                EXTRACTIVE_MODEL_ID,
                EXTRACTIVE_MODEL_ID,
            )
            t = time.perf_counter()
            with tr.span("generate_answer", as_type="generation", model=model_id) as gen:
                raw = extractive_answer(question, sources, stats)
                gen.update(output=raw, usage_details={"input": 0, "output": 0})
            log_call(
                conn,
                purpose="answer",
                provider=provider_name,
                model_id=model_id,
                prompt_version=version,
                status="ok",
                run_id=run_id,
                trace_id=trace_id,
                latency_ms=round((time.perf_counter() - t) * 1000),
            )
        else:
            provider_name, model_id, version = provider.name, provider.model_id, prompt.version
            messages = render_messages(prompt, question, sources, stats)
            with tr.span(
                "generate_answer",
                as_type="generation",
                model=model_id,
                input=messages,
                metadata={"prompt_version": version, "provider": provider_name},
            ) as gen:
                try:
                    result = asyncio.run(
                        provider.generate_structured(messages, None, temperature=0.0)
                    )
                except LLMError as exc:
                    gen.update(level="ERROR", status_message=str(exc)[:300])
                    log_call(
                        conn,
                        purpose="answer",
                        provider=provider_name,
                        model_id=model_id,
                        prompt_version=version,
                        status="error",
                        latency_ms=0,
                        error=str(exc)[:500],
                        run_id=run_id,
                        trace_id=trace_id,
                    )
                    conn.commit()
                    raise
                raw, in_tok, out_tok = (
                    result.text.strip(),
                    result.input_tokens,
                    result.output_tokens,
                )
                gen.update(output=raw, usage_details={"input": in_tok, "output": out_tok})
            log_call(
                conn,
                purpose="answer",
                provider=provider_name,
                model_id=model_id,
                prompt_version=version,
                status="ok",
                latency_ms=result.latency_ms,
                input_tokens=in_tok,
                output_tokens=out_tok,
                run_id=run_id,
                trace_id=trace_id,
            )
        conn.commit()

        fallback: str | None = None
        if guard_statistics and provider is not None and stats is not None and stats.top_skills:
            wrong = statistic_errors(raw, stats, render_sources(sources))
            if wrong or is_refusal(raw):
                fallback = f"wrong statistics: {', '.join(wrong)}" if wrong else "refused"
                log.warning("model_answer_replaced", model=model_id, reason=fallback)
                raw = extractive_answer(question, sources, stats)
                provider_name, model_id, version = (
                    "extractive",
                    EXTRACTIVE_MODEL_ID,
                    EXTRACTIVE_MODEL_ID,
                )

        with tr.span("citation_check", as_type="evaluator") as sp:
            answer_text, check = check_citations(
                raw, len(sources), {stats.label} if stats else set()
            )
            sp.update(output={**asdict(check), "grounded": check.grounded})
        if check.invalid:
            log.warning("invalid_citations_stripped", invalid=check.invalid)
        cited = set(check.cited_sources)
        latency_ms = round((time.perf_counter() - started) * 1000)
        root.update(
            output={"answer": answer_text, "cited": sorted(cited)},
            metadata={"latency_ms": latency_ms, "grounded": check.grounded},
        )
    tr.flush()
    return Answer(
        question=question,
        answer=answer_text,
        citations=[src.citation() for src in sources if src.n in cited],
        stats=stats.as_dict() if stats else None,
        citation_check={**asdict(check), "grounded": check.grounded, "fallback": fallback},
        retrieval=[
            {
                "n": src.n,
                "chunk_id": src.chunk_id,
                "vacancy_id": src.vacancy_id,
                "section": src.section,
                "rrf_score": round(src.score, 6),
                "fulltext_rank": src.ft_rank,
                "vector_rank": src.vec_rank,
            }
            for src in sources
        ],
        provider=provider_name,
        model_id=model_id,
        prompt_version=version,
        embed_model_id=emb.model_id,
        latency_ms=latency_ms,
        input_tokens=in_tok,
        output_tokens=out_tok,
        trace_id=trace_id,
    )


def format_answer(a: Answer) -> str:
    lines = [a.answer, ""]
    if a.stats:
        st = a.stats
        lines.append(
            f"[S1] {st['tables']}, {st['window_start']}..{st['window_end']}, region={st['region'] or 'all'}, "
            f"seniority={st['seniority'] or 'all'}, n={st['n_vacancies']}"
        )
    for c in a.citations:
        lines.append(
            f"[{c['n']}] {c['title']} — {c['company'] or 'n/a'} ({c['source']}, {c['published_at']}) {c['url']}"
        )
    lines.append("")
    lines.append(
        f"answerer={a.provider}:{a.model_id} prompt={a.prompt_version} embed={a.embed_model_id} "
        f"grounded={a.citation_check['grounded']} latency={a.latency_ms}ms"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ask the indexed vacancies a question.")
    parser.add_argument("question")
    parser.add_argument("--region", choices=["UA", "EU_REMOTE", "OTHER"])
    parser.add_argument("--seniority", choices=["intern", "junior", "middle", "senior", "lead"])
    parser.add_argument("--source")
    parser.add_argument("--since", type=lambda v: datetime.fromisoformat(v))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    run_id = str(uuid.uuid4())
    bind_context(run_id=run_id)
    filters = Filters(
        region=args.region, seniority=args.seniority, source=args.source, published_after=args.since
    )
    answer = ask(args.question, settings=s, filters=filters, run_id=run_id)
    if args.json:
        print(json.dumps(asdict(answer), ensure_ascii=False, indent=2, default=str))
    else:
        print(format_answer(answer))


if __name__ == "__main__":
    main()
