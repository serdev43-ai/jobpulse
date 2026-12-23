from datetime import UTC, date, datetime

import pytest

from jobpulse.extraction.prompts import load_prompt
from jobpulse.retrieval.fulltext import query_terms, tsquery_text
from jobpulse.retrieval.rag import (
    NOT_ENOUGH,
    PROMPT_PACKAGE,
    SkillCount,
    Source,
    Stats,
    check_citations,
    detect_language,
    detect_scope,
    extractive_answer,
    render_messages,
    statistic_errors,
    wants_statistics,
)

pytestmark = pytest.mark.unit


def _source(n: int, text: str, vid: str = "v") -> Source:
    return Source(
        n=n, chunk_id=f"c{n}", vacancy_id=f"{vid}{n}", title=f"Data Engineer {n}", company="Acme",
        url=f"https://example.org/{n}", source="dou", region="UA",
        published_at=datetime(2026, 12, 1, tzinfo=UTC), section="requirements", text=text,
        score=0.03, ft_rank=1, vec_rank=2,
    )  # fmt: skip


def _stats(n: int = 3) -> Stats:
    return Stats(
        label="S1", tables="analytics.fct_vacancy", window_start=date(2026, 11, 21),
        window_end=date(2026, 12, 18), region="EU_REMOTE", seniority="junior-friendly",
        n_vacancies=n, top_skills=[SkillCount("Python", 2, 2 / 3), SkillCount("SQL", 1, 1 / 3)],
    )  # fmt: skip


def test_check_citations_keeps_valid_and_strips_invalid() -> None:
    text = "Python is common [S1]. Acme uses Airflow [2][7]. Spark is mentioned [S2]."
    cleaned, check = check_citations(text, n_sources=3, stats_labels={"S1"})
    assert cleaned == "Python is common [S1]. Acme uses Airflow [2]. Spark is mentioned."
    assert check.cited_sources == [2]
    assert check.cited_stats
    assert check.invalid == ["[7]", "[S2]"]
    assert check.uncited_sentences == 1
    assert not check.grounded


def test_check_citations_without_any_citation_is_not_grounded() -> None:
    _, check = check_citations("Learn Python and SQL, they are useful everywhere.", 5, set())
    assert not check.grounded
    assert check.uncited_sentences == 1
    _, ok = check_citations(NOT_ENOUGH["uk"], 0, set())
    assert ok.uncited_sentences == 0


@pytest.mark.parametrize(
    ("question", "region", "seniority"),
    [
        (
            "Which skills should a junior data engineer learn for remote EU roles?",
            "EU_REMOTE",
            "junior",
        ),
        ("Які навички потрібні джуну в Україні?", "UA", "junior"),
        ("Какие навыки нужны сеньору в Европе?", "EU_REMOTE", "senior"),
        ("What does a data engineer do?", None, None),
        ("neural networks for leaders", None, "lead"),
    ],
)
def test_detect_scope(question: str, region: str | None, seniority: str | None) -> None:
    assert detect_scope(question) == (region, seniority)


def test_language_and_statistics_intent() -> None:
    assert detect_language("Які навички?") == "uk"
    assert detect_language("Какие навыки?") == "ru"
    assert detect_language("Which skills?") == "en"
    assert wants_statistics("Which skills are most in demand?")
    assert wants_statistics("Яких навичок найбільше вимагають?")
    assert not wants_statistics("Show me the Ralabs vacancy")


def test_query_terms_drop_stop_words_and_keep_tech_tokens() -> None:
    assert query_terms("Which vacancies need C# and .NET or Node.js?") == [
        "vacancies", "need", "c#", "net", "node.js",
    ]  # fmt: skip
    assert tsquery_text("Які вакансії з Airflow та dbt?") == "вакансії | airflow | dbt"
    assert tsquery_text("what is the") is None


def test_extractive_answer_cites_stats_and_sources() -> None:
    sources = [
        _source(1, "Requirements: Python and Airflow. Nice office."),
        _source(2, "We use dbt and Snowflake every day for analytics."),
    ]
    text = extractive_answer("Which skills for junior EU remote roles? Airflow?", sources, _stats())
    assert "[S1]" in text
    assert "small sample" in text
    assert "Python 2 (67%)" in text
    assert "[1]" in text
    assert "[2]" in text
    _, check = check_citations(text, 2, {"S1"})
    assert check.grounded
    assert not check.invalid


def test_extractive_answer_not_enough_data_in_question_language() -> None:
    assert extractive_answer("Скільки вакансій?", [], None) == NOT_ENOUGH["uk"]
    assert extractive_answer("How many?", [], _stats(0)) == NOT_ENOUGH["en"]


def test_snippet_is_capped_at_300_chars() -> None:
    src = _source(1, "word " * 400)
    assert len(src.citation()["snippet"]) <= 300


@pytest.mark.parametrize(
    ("question", "lang", "name"),
    [("Who needs dbt?", "en", "English"), ("Кому потрібен dbt і Airflow?", "uk", "Ukrainian")],
)
def test_answer_v2_fixes_language_and_refusal_in_code(question: str, lang: str, name: str) -> None:
    prompt = load_prompt("answer_v2", PROMPT_PACKAGE)
    system, user = (
        m["content"] for m in render_messages(prompt, question, [_source(1, "dbt")], None)
    )
    assert f"Write in {name} only" in system
    assert NOT_ENOUGH[lang] in system
    assert question in user
    assert "[1] Data Engineer 1" in user
    assert "{" not in system + user


@pytest.mark.parametrize(
    ("answer", "errors"),
    [
        ("Python is in 67% of matching vacancies and SQL in 33% [S1].", []),
        ("Python (2 vacancies, 67 %), SQL 33% [S1].", []),
        ("Python (64% of matching vacancies) leads [S1].", ["64%", "Python 64%"]),
        ("SQL (67%) and Python (33%) [S1].", ["Python 33%", "SQL 67%"]),
        ("One vacancy offers 100% remote work [1].", []),
        ("- Data Engineer (Python) - 100% Remote: Spark [1]", []),
        ("Python and SQL are the most frequent skills [S1].", []),
    ],
)
def test_statistic_errors(answer: str, errors: list[str]) -> None:
    assert sorted(statistic_errors(answer, _stats(), "Remote 100%")) == errors
