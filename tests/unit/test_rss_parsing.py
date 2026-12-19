import pytest

from jobpulse.ingestion.sources.dou import parse_title
from jobpulse.ingestion.sources.rss import parse_salary

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("segment", "expected"),
    [
        ("$4000–5200", (4000.0, 5200.0, "USD")),
        ("$3000", (3000.0, 3000.0, "USD")),
        ("від $2500", (2500.0, None, "USD")),
        ("до $6000", (None, 6000.0, "USD")),
        ("40 000–60 000 грн", (40000.0, 60000.0, "UAH")),
        ("Київ", (None, None, None)),
        ("віддалено", (None, None, None)),
    ],
)
def test_parse_salary(
    segment: str, expected: tuple[float | None, float | None, str | None]
) -> None:
    assert parse_salary(segment) == expected


def test_parse_dou_title_full() -> None:
    p = parse_title("Senior Data Engineer (SAP / Big Data) в OGD Solutions, $4000–5200, віддалено")
    assert p == {
        "position": "Senior Data Engineer (SAP / Big Data)",
        "company": "OGD Solutions",
        "locations": ["віддалено"],
        "salary": "$4000–5200",
    }


def test_parse_dou_title_company_with_legal_suffix() -> None:
    p = parse_title("Senior AI Engineer в Codebridge Technology, Inc., Київ, віддалено")
    assert p["company"] == "Codebridge Technology, Inc."
    assert p["locations"] == ["Київ", "віддалено"]
    assert p["salary"] is None


def test_parse_dou_title_without_company() -> None:
    assert parse_title("Data Engineer")["company"] is None


def test_empty_body_is_an_error_not_zero_jobs() -> None:
    from jobpulse.ingestion.sources.rss import EmptyFeedError, parse_feed

    with pytest.raises(EmptyFeedError):
        parse_feed("")
    with pytest.raises(EmptyFeedError):
        parse_feed("<html>Service unavailable</html>")
    assert (
        parse_feed(
            '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
        )
        == []
    )
