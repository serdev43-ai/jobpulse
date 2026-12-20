import pytest

from jobpulse.clean.normalize import detect_lang, html_to_text, normalize_whitespace

pytestmark = pytest.mark.unit


def test_html_lists_become_bullets() -> None:
    html = "<h3>Requirements</h3><ul><li>Python</li><li>SQL &amp; dbt</li></ul><p>We offer&nbsp;remote</p>"
    assert html_to_text(html) == "Requirements\n\n- Python\n- SQL & dbt\n\nWe offer remote"


def test_br_and_script_removed() -> None:
    html = "Line one<br>Line two<script>alert(1)</script><style>p{}</style>"
    assert html_to_text(html) == "Line one\nLine two"


def test_empty_html() -> None:
    assert html_to_text(None) == ""
    assert html_to_text("<p> </p>") == ""


def test_bullet_chars_normalized() -> None:
    assert normalize_whitespace("• one\n●  two\n\n\n\nend") == "- one\n- two\n\nend"


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Шукаємо Data Engineer з досвідом роботи з Airflow та dbt. Що ми пропонуємо", "uk"),
        ("Ищем инженера данных с опытом работы с Airflow и dbt. Мы предлагаем", "ru"),
        ("We are looking for a Data Engineer with experience in Airflow and dbt.", "en"),
        (
            "Wir suchen einen Data Engineer (m/w/d) mit Erfahrung in Airflow und dbt für unser Team.",
            "de",
        ),
        ("12345 !!!", "other"),
    ],
)
def test_detect_lang(text: str, lang: str) -> None:
    assert detect_lang(text) == lang


def test_clean_inline_decodes_double_escaped_entities() -> None:
    from jobpulse.clean.normalize import clean_inline

    assert clean_inline("Knowledge Graphs &amp;amp; Ontologies") == "Knowledge Graphs & Ontologies"
    assert clean_inline("R&amp;D  Data\nEngineer") == "R&D Data Engineer"
    assert clean_inline("AT&T") == "AT&T"
    assert clean_inline(None) is None
