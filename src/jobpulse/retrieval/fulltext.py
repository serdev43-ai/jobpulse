"""Full-text candidates: tsvector('simple' + unaccent) ranked with ts_rank_cd.

Why OR instead of websearch_to_tsquery's implicit AND: users ask questions ("which skills does a
junior data engineer need..."), and AND over every word of a question matches almost nothing.
Question words are dropped with a small uk/ru/en/de stop list, the remaining terms are OR-ed and
ts_rank_cd rewards chunks that cover more of them (title-line terms weigh more: weight A).
Quoted phrases and `-term` from websearch syntax are not needed for a question box.
"""

from __future__ import annotations

import re
from typing import Any

import psycopg

from jobpulse.retrieval.filters import Filters

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "to",
        "vs",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "які",
        "який",
        "яка",
        "яке",
        "як",
        "що",
        "чи",
        "для",
        "на",
        "та",
        "і",
        "й",
        "в",
        "у",
        "з",
        "із",
        "до",
        "по",
        "про",
        "це",
        "від",
        "або",
        "при",
        "а",
        "але",
        "який",
        "какие",
        "какой",
        "какая",
        "как",
        "что",
        "ли",
        "для",
        "на",
        "и",
        "в",
        "у",
        "с",
        "из",
        "до",
        "по",
        "про",
        "это",
        "от",
        "или",
        "при",
        "а",
        "но",
        "der",
        "die",
        "das",
        "und",
        "oder",
        "mit",
        "für",
        "ein",
        "eine",
        "ist",
        "sind",
        "wie",
        "was",
        "welche",
    ]
)
_WORD = re.compile(r"[\w+#.]+", re.UNICODE)


def query_terms(query: str) -> list[str]:
    """Lower-cased terms without stop words, de-duplicated in order."""
    seen: dict[str, None] = {}
    for raw in _WORD.findall(query.lower()):
        term = raw.strip(".")
        if len(term) < 2 or term in STOPWORDS:
            continue
        seen.setdefault(term, None)
    return list(seen)


def tsquery_text(query: str) -> str | None:
    """'a | b | c' for to_tsquery('simple', unaccent(...)); None if nothing searchable is left."""
    terms = [re.sub(r"[^\w]", "", t) for t in query_terms(query)]
    terms = [t for t in terms if t]
    return " | ".join(terms) if terms else None


FULLTEXT_CTE = """
ft AS (
    SELECT c.chunk_id, c.vacancy_id,
           row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q.query) DESC, c.chunk_id) AS rank,
           ts_rank_cd(c.tsv, q.query) AS score
    FROM core.chunks c
    CROSS JOIN (SELECT to_tsquery('simple', core.immutable_unaccent(%(tsq)s)) AS query) q
    {joins}
    WHERE c.tsv @@ q.query {filters}
    ORDER BY rank
    LIMIT %(candidates)s
)
"""


def fulltext_search(
    conn: psycopg.Connection[Any],
    query: str,
    *,
    candidates: int = 50,
    filters: Filters | None = None,
) -> list[tuple[str, str, int, float]]:
    """[(chunk_id, vacancy_id, rank, score)] best first."""
    tsq = tsquery_text(query)
    if tsq is None:
        return []
    f = filters or Filters()
    where, params = f.sql()
    sql = "WITH " + FULLTEXT_CTE.format(joins=f.joins(), filters=where) + " SELECT * FROM ft"  # noqa: S608 (fixed SQL fragments; values are bound params)
    rows = conn.execute(sql.encode(), {"tsq": tsq, "candidates": candidates, **params}).fetchall()
    return [(r[0], r[1], int(r[2]), float(r[3])) for r in rows]
