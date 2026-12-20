"""Read-only queries behind the REST API, the MCP server and the demo export.

One module so the three surfaces cannot drift apart: each function takes an open connection and
returns pydantic models (validated, documented in OpenAPI, JSON-serialisable for MCP and the
static demo). Everything reads `analytics.*` marts or `core.chunks`/`core.vacancies`; nothing
writes. Snippets are capped at 300 characters (source terms, docs/sources.md).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from jobpulse.embeddings.embedder import Embedder
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.hybrid import search
from jobpulse.retrieval.rag import load_sources

Region = Literal["ALL", "UA", "EU_REMOTE", "OTHER"]
Seniority = Literal["intern", "junior", "middle", "senior", "lead"]
MIN_SALARY_N = 5  # salary cells with fewer vacancies are hidden everywhere


# --------------------------------------------------------------------------------------------
# models
# --------------------------------------------------------------------------------------------
class VacancyHit(BaseModel):
    vacancy_id: str
    title: str
    company: str | None
    url: str = Field(description="Original vacancy page (attribution).")
    source: str = Field(description="Where it was published: dou, djinni, himalayas, ...")
    region: str
    published_at: date
    section: str = Field(description="Which part of the vacancy matched.")
    snippet: str = Field(max_length=301)
    score: float = Field(description="Reciprocal Rank Fusion score.")
    fulltext_rank: int | None
    vector_rank: int | None


class SearchResult(BaseModel):
    query: str
    total_returned: int
    offset: int
    items: list[VacancyHit]


class WeeklyCount(BaseModel):
    week: date
    n: int
    share: float


class SkillTrend(BaseModel):
    skill_id: str
    skill: str
    category: str | None
    is_ai_skill: bool
    n_last_4w: int
    n_prior_4w: int
    share_last_4w: float
    share_change_pp: float | None = Field(description="Share change vs the prior 4 weeks, in pp.")
    weekly: list[WeeklyCount]


class SkillTrends(BaseModel):
    region: str
    weeks: int
    window_start: date | None
    window_end: date | None
    total_vacancies_last_4w: int
    skills: list[SkillTrend]


class Partner(BaseModel):
    skill_id: str
    skill: str
    n_both: int
    confidence: float = Field(
        description="Share of vacancies with the chosen skill that also ask for this one."
    )
    lift: float


class Cooccurrence(BaseModel):
    skill_id: str
    skill: str
    period: str
    n_with_skill: int
    n_total: int
    partners: list[Partner]


class SalaryBand(BaseModel):
    seniority: str
    skill_id: str
    skill: str
    currency: str
    n: int
    p25: float
    median: float
    p75: float


class SalaryBands(BaseModel):
    min_n: int = MIN_SALARY_N
    note: str = "USD per month, normalised with monthly NBU rates; cells with n < 5 are hidden."
    bands: list[SalaryBand]


class ShareWeek(BaseModel):
    week: date
    region: str
    total_vacancies: int
    n: int
    share: float | None


class ShareSeries(BaseModel):
    metric: str
    definition: str
    points: list[ShareWeek]


class Skill(BaseModel):
    skill_id: str
    skill: str
    category: str | None
    is_ai_skill: bool


# --------------------------------------------------------------------------------------------
# queries
# --------------------------------------------------------------------------------------------
def search_vacancies(
    conn: psycopg.Connection[Any],
    embedder: Embedder,
    query: str,
    *,
    region: str | None = None,
    seniority: str | None = None,
    since: datetime | None = None,
    limit: int = 10,
    offset: int = 0,
    rrf_k: int = 60,
    candidates: int = 50,
    ef_search: int = 80,
) -> SearchResult:
    """Hybrid search, one row per vacancy (its best chunk)."""
    filters = Filters(
        region=None if region in (None, "ALL") else region,
        seniority=seniority,
        published_after=since,
    )
    qv = embedder.embed_query([query])[0]
    hits = search(
        conn,
        query,
        qv,
        embedder.model_id,
        mode="hybrid",
        k=rrf_k,
        candidates=max(candidates, offset + limit),
        max_per_vacancy=1,
        top_k=offset + limit,
        ef_search=ef_search,
        filters=filters,
    )
    conn.rollback()  # SET LOCAL ends with the transaction
    sources = load_sources(conn, hits[offset:])
    items = [
        VacancyHit(
            vacancy_id=s.vacancy_id,
            title=s.title,
            company=s.company,
            url=s.url,
            source=s.source,
            region=s.region,
            published_at=s.published_at.date(),
            section=s.section,
            snippet=s.snippet,
            score=round(s.score, 6),
            fulltext_rank=s.ft_rank,
            vector_rank=s.vec_rank,
        )
        for s in sources
    ]
    return SearchResult(query=query, total_returned=len(items), offset=offset, items=items)


def skill_trends(
    conn: psycopg.Connection[Any],
    *,
    region: str = "ALL",
    weeks: int = 8,
    top: int = 15,
    skill: str | None = None,
) -> SkillTrends:
    """Top skills by vacancies in the last 4 weeks, with share change and a weekly series."""
    with conn.cursor(row_factory=dict_row) as cur:
        bounds = cur.execute(
            "SELECT max(iso_week) AS last FROM analytics.mart_skill_demand_weekly WHERE region = %s",
            (region,),
        ).fetchone()
        last = bounds["last"] if bounds else None
        if last is None:
            return SkillTrends(
                region=region,
                weeks=weeks,
                window_start=None,
                window_end=None,
                total_vacancies_last_4w=0,
                skills=[],
            )
        latest = cur.execute(
            """SELECT m.skill_id, d.canonical_name AS skill, d.category, d.is_ai_skill,
                      m.n_last_4w, m.n_prior_4w, m.share_last_4w, m.share_change_pp,
                      m.total_last_4w
               FROM analytics.mart_skill_demand_weekly m
               JOIN analytics.dim_skill d USING (skill_id)
               WHERE m.region = %(r)s AND m.iso_week = %(w)s
                 AND (%(s)s::text IS NULL OR m.skill_id = %(s)s OR d.canonical_name ILIKE %(s)s)
               ORDER BY m.n_last_4w DESC, m.skill_id
               LIMIT %(top)s""",
            {"r": region, "w": last, "s": skill, "top": top},
        ).fetchall()
        ids = [r["skill_id"] for r in latest]
        series = cur.execute(
            """SELECT skill_id, iso_week, n_vacancies, share
               FROM analytics.mart_skill_demand_weekly
               WHERE region = %(r)s AND skill_id = ANY(%(ids)s)
                 AND iso_week > %(last)s::date - make_interval(weeks => %(weeks)s)
               ORDER BY iso_week""",
            {"r": region, "ids": ids, "last": last, "weeks": weeks},
        ).fetchall()
    weekly: dict[str, list[WeeklyCount]] = {}
    for r in series:
        weekly.setdefault(r["skill_id"], []).append(
            WeeklyCount(week=r["iso_week"], n=r["n_vacancies"], share=float(r["share"]))
        )
    first = min((w.week for ws in weekly.values() for w in ws), default=last)
    return SkillTrends(
        region=region,
        weeks=weeks,
        window_start=first,
        window_end=last,
        total_vacancies_last_4w=int(latest[0]["total_last_4w"]) if latest else 0,
        skills=[
            SkillTrend(
                skill_id=r["skill_id"],
                skill=r["skill"],
                category=r["category"],
                is_ai_skill=bool(r["is_ai_skill"]),
                n_last_4w=r["n_last_4w"],
                n_prior_4w=r["n_prior_4w"],
                share_last_4w=float(r["share_last_4w"] or 0),
                share_change_pp=None
                if r["share_change_pp"] is None
                else float(r["share_change_pp"]),
                weekly=weekly.get(r["skill_id"], []),
            )
            for r in latest
        ],
    )


def cooccurrence(
    conn: psycopg.Connection[Any], skill: str, *, period: str = "all_time", limit: int = 15
) -> Cooccurrence | None:
    """Skills that appear together with `skill` (id or name), strongest lift first."""
    with conn.cursor(row_factory=dict_row) as cur:
        found = cur.execute(
            """SELECT skill_id, canonical_name FROM analytics.dim_skill
               WHERE skill_id = %(s)s OR lower(canonical_name) = lower(%(s)s) LIMIT 1""",
            {"s": skill},
        ).fetchone()
        if found is None:
            return None
        rows = cur.execute(
            """SELECT CASE WHEN m.skill_a_id = %(id)s THEN m.skill_b_id ELSE m.skill_a_id END AS partner,
                      m.n_both, m.n_total,
                      CASE WHEN m.skill_a_id = %(id)s THEN m.n_a ELSE m.n_b END AS n_with,
                      CASE WHEN m.skill_a_id = %(id)s THEN m.confidence_a_to_b
                           ELSE m.confidence_b_to_a END AS confidence,
                      m.lift
               FROM analytics.mart_skill_cooccurrence m
               WHERE m.period = %(p)s AND %(id)s IN (m.skill_a_id, m.skill_b_id)
               ORDER BY m.lift DESC, m.n_both DESC
               LIMIT %(lim)s""",
            {"id": found["skill_id"], "p": period, "lim": limit},
        ).fetchall()
        names = {
            r["skill_id"]: r["canonical_name"]
            for r in cur.execute(
                "SELECT skill_id, canonical_name FROM analytics.dim_skill WHERE skill_id = ANY(%s)",
                ([r["partner"] for r in rows],),
            ).fetchall()
        }
    return Cooccurrence(
        skill_id=found["skill_id"],
        skill=found["canonical_name"],
        period=period,
        n_with_skill=int(rows[0]["n_with"]) if rows else 0,
        n_total=int(rows[0]["n_total"]) if rows else 0,
        partners=[
            Partner(
                skill_id=r["partner"],
                skill=names.get(r["partner"], r["partner"]),
                n_both=r["n_both"],
                confidence=float(r["confidence"]),
                lift=float(r["lift"]),
            )
            for r in rows
        ],
    )


def salary_bands(
    conn: psycopg.Connection[Any], *, seniority: str | None = None, skill: str | None = None
) -> SalaryBands:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT m.seniority, m.skill_id,
                      coalesce(d.canonical_name, 'all skills') AS skill,
                      m.currency_normalized AS currency, m.n, m.p25, m.median, m.p75
               FROM analytics.mart_salary_bands m
               LEFT JOIN analytics.dim_skill d USING (skill_id)
               WHERE m.n >= %(min_n)s
                 AND (%(sen)s::text IS NULL OR m.seniority = %(sen)s)
                 AND (%(sk)s::text IS NULL OR m.skill_id = %(sk)s
                      OR lower(d.canonical_name) = lower(%(sk)s))
               ORDER BY m.seniority, m.n DESC, m.skill_id""",
            {"min_n": MIN_SALARY_N, "sen": seniority, "sk": skill},
        ).fetchall()
    return SalaryBands(
        bands=[
            SalaryBand(
                seniority=r["seniority"],
                skill_id=r["skill_id"],
                skill=r["skill"],
                currency=r["currency"],
                n=r["n"],
                p25=float(r["p25"]),
                median=float(r["median"]),
                p75=float(r["p75"]),
            )
            for r in rows
        ]
    )


def _share_series(
    conn: psycopg.Connection[Any], table: str, n_col: str, share_col: str, region: str | None
) -> list[ShareWeek]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT iso_week, region, total_vacancies, {n_col} AS n, {share_col} AS share
                FROM analytics.{table}
                WHERE %(r)s::text IS NULL OR region = %(r)s
                ORDER BY iso_week, region""".encode(),  # noqa: S608 - identifiers are constants
            {"r": region},
        ).fetchall()
    return [
        ShareWeek(
            week=r["iso_week"],
            region=r["region"],
            total_vacancies=r["total_vacancies"],
            n=r["n"],
            share=None if r["share"] is None else float(r["share"]),
        )
        for r in rows
    ]


def junior_share(conn: psycopg.Connection[Any], region: str | None = None) -> ShareSeries:
    return ShareSeries(
        metric="junior_share",
        definition="Share of vacancies with a known seniority that are intern/junior or say no "
        "commercial experience is needed.",
        points=_share_series(
            conn, "mart_junior_share_weekly", "junior_friendly_vacancies", "junior_share", region
        ),
    )


def ai_skill_share(conn: psycopg.Connection[Any], region: str | None = None) -> ShareSeries:
    return ShareSeries(
        metric="ai_share",
        definition="Share of vacancies asking for at least one AI/LLM skill (dim_skill.is_ai_skill).",
        points=_share_series(conn, "mart_ai_skill_trend", "ai_vacancies", "ai_share", region),
    )


def skills(conn: psycopg.Connection[Any]) -> list[Skill]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT skill_id, canonical_name, category, is_ai_skill
               FROM analytics.dim_skill ORDER BY canonical_name"""
        ).fetchall()
    return [
        Skill(
            skill_id=r["skill_id"],
            skill=r["canonical_name"],
            category=r["category"],
            is_ai_skill=bool(r["is_ai_skill"]),
        )
        for r in rows
    ]
