import pytest

from jobpulse.clean.pii import contains_pii, redact

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Send CV to jobs.hr@acme-corp.com today", "Send CV to [EMAIL] today"),
        ("Пишіть на olena.p@ukr.net або дзвоніть", "Пишіть на [EMAIL] або дзвоніть"),
        ("email: ivan [at] company [dot] ua", "email: [EMAIL]"),
        ("Tel: +380 67 123 45 67", "Tel: [PHONE]"),
        ("Телефон: +38 (050) 123-45-67", "Телефон: [PHONE]"),
        ("дзвоніть 067-123-45-67 з 9 до 18", "дзвоніть [PHONE] з 9 до 18"),
        ("Call (044) 234 56 78", "Call [PHONE]"),
        ("Berlin office +49 30 1234567", "Berlin office [PHONE]"),
        ("Telegram: @olena_recruiter", "Telegram: [HANDLE]"),
        ("Write me https://t.me/ivan_hr please", "Write me [HANDLE] please"),
        ("t.me/joinchat/AbCdEf", "[HANDLE]"),
        ("WhatsApp: https://wa.me/380671234567", "WhatsApp: [HANDLE]"),
        ("Viber viber://chat?number=%2B380671234567", "Viber [HANDLE]"),
        ("profile https://www.linkedin.com/in/olena-petrenko-123/", "profile [HANDLE]"),
        ("Contact: Olena Petrenko", "Contact: [NAME]"),
        ("Recruiter - John Smith, ext. 5", "Recruiter - [NAME], ext. 5"),
        ("Контактна особа: Ірина Коваленко", "Контактна особа: [NAME]"),
        ("Контактное лицо: Мария Иванова", "Контактное лицо: [NAME]"),
        # Signature block: name alone on a line, recruiting title on the next (or after a blank).
        (
            "Gerne auch über\n\nAnna Beispiel\n\nSenior Recruiting Specialist\n\n[PHONE]",
            "Gerne auch über\n\n[NAME]\n\nSenior Recruiting Specialist\n\n[PHONE]",
        ),
        ("Олена Приклад\nHR Business Partner", "[NAME]\nHR Business Partner"),
        ("Іван Тестовий\nрекрутерка компанії", "[NAME]\nрекрутерка компанії"),
    ],
)
def test_redacts(text: str, expected: str) -> None:
    assert redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Salary $4000–5200 per month",
        "Зарплата від 60 000 грн",
        "Experience 2020-2024 with Spark 3.5",
        "We use Python 3.12, dbt 1.10 and Airflow 3",
        "Company page https://www.linkedin.com/company/acme",
        "Apply at https://jobs.dou.ua/companies/acme/vacancies/383250/",
        "Contact us via the form",
        "vacancy id 383250, budget 1500000",
        "SQL Server 2019 and Kafka on port 9092",
        "HR: our team will reply within 2 days",
    ],
)
def test_keeps_non_pii(text: str) -> None:
    assert redact(text) == text
    assert not contains_pii(text)


def test_empty_and_none() -> None:
    assert redact(None) == ""
    assert redact("") == ""
    assert not contains_pii(None)


def test_company_name_kept() -> None:
    text = "Data Engineer в Tieto Ukraine (ex-Infopulse Ukraine), Київ"
    assert redact(text) == text


def test_multiple_items_in_one_text() -> None:
    text = "HR: Anna Bondar, anna@x.io, +380501112233, tg @anna_b"
    out = redact(text)
    assert "anna@x.io" not in out
    assert "+380501112233" not in out
    assert "@anna_b" not in out
    assert "Anna Bondar" not in out
