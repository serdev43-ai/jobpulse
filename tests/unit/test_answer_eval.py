"""Answer evaluation: each metric on answers whose correct score is obvious by eye."""

from datetime import UTC, date, datetime
from typing import Any

import pytest

from jobpulse.evaluation.answer_eval import (
    attributions,
    in_language,
    is_relevant,
    number_support,
    numbers,
    score_answer,
    statistics_right,
    summarize_answers,
)
from jobpulse.retrieval.rag import Answer, SkillCount, Stats, claim_sentences, is_refusal

pytestmark = pytest.mark.unit

QUESTION = {"relevance_rule": {"scope": "text", "regex": "clickhouse", "region": None}}


def _row(vid: str, text: str) -> dict[str, Any]:
    return {
        "chunk_id": f"c-{vid}", "vacancy_id": vid, "title": "Data Engineer", "company": "Acme",
        "region": "UA", "published_at": datetime(2026, 12, 1, tzinfo=UTC), "text": text,
        "description_clean": text,
    }  # fmt: skip


def _answer(text: str, cited: list[str], *, invalid: list[str] | None = None) -> Answer:
    return Answer(
        question="Who needs ClickHouse?", answer=text,
        citations=[{"n": i + 1, "vacancy_id": v, "company": "Acme"} for i, v in enumerate(cited)], stats=None,
        citation_check={"grounded": bool(cited) and not invalid, "invalid": invalid or []},
        retrieval=[], provider="fake", model_id="m", prompt_version="p", embed_model_id="e",
        latency_ms=10, input_tokens=5, output_tokens=5,
    )  # fmt: skip


def test_numbers_ignore_citations_and_list_markers() -> None:
    assert numbers("1. Acme needs 5 years [2]\n2) Pays 4,000 USD [S1]") == ["5", "4,000"]
    assert number_support("Needs 5 years, pays 9000 [1].", "at least 5 years") == (1, 2)


def test_score_answer_counts_uncited_and_irrelevant_sources() -> None:
    rows = [_row("a", "We run ClickHouse, 3 years"), _row("b", "We run Postgres")]
    a = _answer("Acme needs ClickHouse and 3 years [1]. Beta needs it with 7 years.", ["a", "b"])
    s = score_answer(a, QUESTION, rows)
    assert (s["claims"], s["claims_cited"]) == (2, 1)
    assert (s["cited"], s["cited_relevant"], s["context_relevant"]) == (2, 1, 1)
    assert (s["numbers"], s["numbers_supported"]) == (2, 1)
    assert s["answered"]
    assert s["grounded"]
    assert s["same_language"]


def test_refusal_is_not_an_answer_and_is_left_out_of_pooled_shares() -> None:
    refusal = score_answer(_answer("Not enough data in the indexed vacancies.", []), QUESTION, [])
    good = score_answer(
        _answer("Acme needs ClickHouse [1].", ["a"]), QUESTION, [_row("a", "ClickHouse")]
    )
    m = summarize_answers([refusal, good])
    assert not refusal["answered"]
    assert m["n_answerable"] == 1  # nothing relevant was retrieved for the refused question
    assert m["answered"] == 1.0
    assert m["grounded"] == 1.0
    assert m["claims_cited"] == 1.0
    assert m["numbers_in_context"] is None
    assert summarize_answers([]) == {"n": 0}


def test_refusal_with_a_citation_is_still_a_refusal() -> None:
    assert is_refusal("Not enough data in the indexed vacancies. [S1]")
    assert not is_refusal("None of the vacancies mention Flink [1].")


def test_claim_sentences_skip_headings_and_refusal() -> None:
    text = "Examples:\nAcme needs dbt [1].\nNot enough data in the indexed vacancies."
    assert claim_sentences(text) == ["Acme needs dbt [1]."]


@pytest.mark.parametrize(
    ("text", "lang", "ok"),
    [
        ("Senior Data Engineer (Азов): needs dbt and a lot of streaming [1]", "en", True),
        ("Вакансії з dbt: Senior Data Engineer (Acme) [1]", "en", False),
        ("Вакансії з dbt: Senior Data Engineer (Acme) [1]", "uk", True),
        ("Эти вакансии требуют dbt: Data Engineer [1]", "ru", True),
        ("Удаленних вакансій в Европі є дві [1]", "ru", False),
        ("Analytics Engineer (Intetics) [1]", "uk", False),
        ("ClickHouse 出现在以下职位", "ru", False),
    ],
)
def test_in_language(text: str, lang: str, ok: bool) -> None:
    assert in_language(text, lang) is ok


def test_judged_ids_are_used_when_there_is_no_rule() -> None:
    q = {"relevant_vacancy_ids": ["a"]}
    assert is_relevant(q, _row("a", "anything"))
    assert not is_relevant(q, _row("b", "anything"))


def test_a_citation_after_the_full_stop_counts() -> None:
    parts = claim_sentences("Acme needs dbt. [1][S1] Beta needs Airflow.\nGamma needs Spark! [2]")
    assert parts == ["Acme needs dbt [1][S1].", "Beta needs Airflow.", "Gamma needs Spark [2]!"]


def test_attributions_catch_a_vacancy_listed_under_another_company() -> None:
    rows = [{"company": "Mind Studios"}, {"company": "Codebridge Technology, Inc."}]
    a = _answer(
        "Two vacancies ask for RAG [1][2].\n"
        "- Senior AI Engineer (Mind Studios): RAG in production [1][2]\n"
        "- Senior AI Engineer (Codebridge): RAG experience [2]\n"
        "- AI Engineer: RAG [1]",
        ["a", "b"],
    )
    a.citations = [{"n": i + 1, "vacancy_id": "v", **r} for i, r in enumerate(rows)]
    assert attributions(a, rows) == (2, 3)


def test_statistics_right_is_only_judged_when_there_were_statistics() -> None:
    a = _answer("Python (64%) leads [S1].", [])
    assert statistics_right(a, "") is None
    a.stats = Stats(
        label="S1", tables="t", window_start=date(2026, 11, 26), window_end=date(2026, 12, 23),
        region="UA", seniority=None, n_vacancies=80, top_skills=[SkillCount("Python", 64, 0.8)],
    ).as_dict()  # fmt: skip
    assert statistics_right(a, "") is False
    a.answer = "Python (80%) leads [S1]."
    assert statistics_right(a, "") is True
    a.answer = "Not enough data in the indexed vacancies."
    assert statistics_right(a, "") is False
