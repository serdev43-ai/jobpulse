import pytest

from jobpulse.ingestion.relevance import drop_reason, is_eu_compatible, is_relevant_role

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "title",
    [
        "Senior Data Engineer",
        "Big Data Engineer (Spark)",
        "Analytics Engineer (dbt)",
        "ML Engineer",
        "Machine Learning Engineer",
        "Senior AI Engineer Python",
        "LLM Engineer",
        "MLOps Engineer",
        "ETL Developer",
        "Data Architect",
        "Інженер з даних",
    ],
)
def test_relevant_roles(title: str) -> None:
    assert is_relevant_role(title)


@pytest.mark.parametrize(
    "title",
    [
        "Frontend Developer",
        "Product Owner — AI Reporting",
        "Data Scientist",
        "QA Engineer",
        "Sales Manager",
    ],
)
def test_irrelevant_roles(title: str) -> None:
    assert not is_relevant_role(title)


def test_tags_can_make_role_relevant() -> None:
    assert is_relevant_role("Backend Engineer", ["Airflow", "Python"])


@pytest.mark.parametrize(
    ("locations", "ok"),
    [
        ([], True),
        (["Poland"], True),
        (["Europe"], True),
        (["EMEA"], True),
        (["Worldwide"], True),
        (["Berlin, Germany"], True),
        (["UK Only"], True),
        (["United States"], False),
        (["US Only"], False),
        (["Mexico"], False),
        (["India", "United States"], False),
        (["Latin America"], False),
    ],
)
def test_eu_compatible(locations: list[str], ok: bool) -> None:
    assert is_eu_compatible(locations, empty_means_worldwide=True) is ok


def test_drop_reason() -> None:
    assert drop_reason("Data Engineer", [], ["Poland"]) is None
    assert drop_reason("Designer", [], ["Poland"]) == "role"
    assert drop_reason("Data Engineer", [], ["US Only"]) == "location"
    assert drop_reason("Data Engineer", [], None) is None
