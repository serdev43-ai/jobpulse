import itertools
from datetime import UTC, datetime

import pytest

from jobpulse.embeddings.chunking import (
    CHUNKER_VERSION,
    MAX_CHARS,
    OVERLAP_CHARS,
    VacancyDoc,
    chunk_vacancy,
    detect_heading,
    split_long,
    split_sections,
)

pytestmark = pytest.mark.unit


def _doc(description: str, **kw: object) -> VacancyDoc:
    base: dict[str, object] = {
        "vacancy_id": "v1",
        "content_hash": "h1",
        "title": "Senior Data Engineer",
        "company": "Acme",
        "region": "UA",
        "published_at": datetime(2026, 12, 1, tzinfo=UTC),
        "description": description,
        "seniority": "senior",
        "remote_policy": "remote",
        "skills": ("Python", "dbt"),
        "salary": "4000-5000 USD/month",
    }
    base.update(kw)
    return VacancyDoc(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("line", "section"),
    [
        ("Requirements:", "requirements"),
        ("**What you'll do**", "responsibilities"),
        ("Nice to have", "nice_to_have"),
        ("We offer:", "offer"),
        ("Вимоги:", "requirements"),
        ("Обов’язки", "responsibilities"),
        ("Буде плюсом:", "nice_to_have"),
        ("Ми пропонуємо", "offer"),
        ("Требования к кандидату:", "requirements"),
        ("Обязанности:", "responsibilities"),
        ("Мы предлагаем:", "offer"),
        ("Deine Aufgaben", "responsibilities"),
        ("About Surfline", "about"),
        ("- Python and SQL", None),
        ("About 50 engineers work on the platform today.", None),
        ("Requirements are discussed with the client during onboarding sessions", None),
    ],
)
def test_detect_heading(line: str, section: str | None) -> None:
    assert detect_heading(line) == section


def test_split_sections_in_three_languages() -> None:
    text = "Intro text.\nВимоги:\n- Python\nОбязанности:\n- build pipelines\nWe offer:\n- remote"
    assert split_sections(text) == [
        ("intro", "Intro text."),
        ("requirements", "- Python"),
        ("responsibilities", "- build pipelines"),
        ("offer", "- remote"),
    ]


def test_split_long_respects_size_and_overlaps() -> None:
    sentences = [f"Sentence number {i} talks about pipelines and data quality." for i in range(80)]
    pieces = split_long(" ".join(sentences))
    assert len(pieces) > 1
    assert all(len(p) <= MAX_CHARS for p in pieces)
    for a, b in itertools.pairwise(pieces):
        # the next piece starts with whole sentences repeated from the end of the previous one
        overlap = max(k for k in range(len(b) + 1) if a.endswith(b[:k]))
        assert 0 < overlap <= OVERLAP_CHARS
        assert b[:overlap].startswith("Sentence number")
    assert all(len(p) > OVERLAP_CHARS for p in pieces)


def test_split_long_hard_cuts_run_on_text() -> None:
    pieces = split_long("x" * (MAX_CHARS * 3))
    assert all(len(p) <= MAX_CHARS for p in pieces)
    assert sum(len(p) for p in pieces) >= MAX_CHARS * 3


def test_chunks_have_header_card_and_stable_ids() -> None:
    body = "Requirements:\n" + "\n".join(
        f"- skill {i} with enough words to matter" for i in range(5)
    )
    chunks = chunk_vacancy(_doc(body))
    assert [c.kind for c in chunks] == ["section", "card"]
    header = "Senior Data Engineer | Acme | UA | senior | 2026-12-01"
    assert all(c.title_line == header for c in chunks)
    assert chunks[0].embed_text.startswith(header + "\n")
    assert "Skills: Python, dbt" in chunks[-1].text
    assert "Salary: 4000-5000 USD/month" in chunks[-1].text
    assert all(c.chunker_version == CHUNKER_VERSION for c in chunks)
    again = chunk_vacancy(_doc(body))
    assert [c.chunk_id for c in chunks] == [c.chunk_id for c in again]
    assert [c.chunk_hash for c in chunks] == [c.chunk_hash for c in again]
    changed = chunk_vacancy(_doc(body, seniority="lead"))
    assert changed[0].chunk_hash != chunks[0].chunk_hash  # header is part of the hash


def test_small_sections_are_merged() -> None:
    chunks = chunk_vacancy(_doc("Intro.\nRequirements:\n- Python\nWe offer:\n- remote"))
    sections = [c for c in chunks if c.kind == "section"]
    assert len(sections) == 1
    assert sections[0].section == "intro+requirements+offer"
