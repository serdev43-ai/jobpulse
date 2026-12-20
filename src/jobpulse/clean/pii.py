"""PII redaction for vacancy text.

Runs before text is stored in `core`, sent to any LLM, traced, or embedded. We replace contact
details of people with tokens, keeping the rest of the text intact:

    emails → [EMAIL]   phones → [PHONE]   messenger handles/links, personal profiles → [HANDLE]
    "Contact: Olena Petrenko" → "Contact: [NAME]"

Company names and the vacancy URL are not personal data and are kept. Regexes are deliberately
conservative on phones (need + prefix or Ukrainian 0XX format and 9–15 digits) so salaries,
years and IDs survive. Order matters: emails before @handles, links before handles.
"""

from __future__ import annotations

import re

EMAIL = "[EMAIL]"
PHONE = "[PHONE]"
HANDLE = "[HANDLE]"
NAME = "[NAME]"

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b[\w.+-]+\s*(?:\[at\]|\(at\)|\{at\})\s*[\w-]+(?:\s*(?:\[dot\]|\(dot\)|\{dot\}|\.)\s*[\w-]+)+",
    re.IGNORECASE,
)
_LINK_RES = (
    re.compile(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/[\w+/-]+", re.I),
    re.compile(
        r"(?:https?://)?(?:wa\.me|api\.whatsapp\.com/send|chat\.whatsapp\.com)[^\s<>)\]\"']*", re.I
    ),
    re.compile(r"viber://[^\s<>)\]\"']+", re.I),
    # Personal profiles only; company pages (/company/) are kept.
    re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[\w%-]+/?", re.I),
)
_HANDLE_RE = re.compile(r"(?<![\w.@/\[])@[A-Za-z][A-Za-z0-9_]{3,31}\b")
_PHONE_CANDIDATE_RE = re.compile(
    r"(?<![\w+])(?:\+\d[\d\s().-]{7,20}\d|\(?0\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2})(?![\w])"
)
_NAME_LABEL = (
    r"(?:contact\s+person|contact|recruiter|hr\s+manager|hr(?=\s*:)|hiring\s+manager|talent\s+acquisition"
    r"|контактна\s+особа|контактное\s+лицо|контакт|рекрутер|пишіть|пишите|звертайтесь|обращайтесь)"
)
_NAME_WORD = r"[A-ZА-ЯІЇЄҐ][a-zа-яіїєґ'’-]+"
_NAME_RE = re.compile(
    rf"(?P<label>\b{_NAME_LABEL}\b\s*[:\-–—]?\s*)(?P<name>{_NAME_WORD}(?:\s+{_NAME_WORD}){{0,2}})",
    re.IGNORECASE,
)
# Words after a label that are not names ("Contact us", "Contact: HR team").
_NOT_NAMES = frozenset(
    {
        "us",
        "me",
        "our",
        "the",
        "hr",
        "team",
        "info",
        "нас",
        "нам",
        "нашого",
        "нашому",
        "via",
        "with",
    }
)


# An email-style signature: a 2–3 word capitalised name alone on its line, followed (after at most
# one blank line) by a recruiting job title. Seen on arbeitnow: "Laura K…\n\nSenior Recruiting
# Specialist". Only the name is replaced; the title stays.
_SIGNATURE_RE = re.compile(
    rf"^(?P<name>{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{1,2}})[ \t]*\n(?:[ \t]*\n)?"
    r"(?P<title>[ \t]*(?![-•*–])[^\n]{0,40}(?i:recruiter|recruiting|talent[ \t]+acquisition"
    r"|people[ \t]+partner|\bhr[ \t]+(?:manager|business|generalist|specialist|partner)"
    r"|рекрутер|hr-менеджер|кадров)[^\n]{0,40})$",
    re.MULTILINE,
)


_HEADING_WORDS = frozenset(
    [
        "the",
        "our",
        "about",
        "data",
        "engineer",
        "engineering",
        "team",
        "hiring",
        "interview",
        "process",
        "senior",
        "junior",
        "lead",
        "manager",
        "benefits",
        "requirements",
        "what",
        "why",
        "how",
        "we",
        "offer",
        "contact",
    ]
)


def _redact_signature(m: re.Match[str]) -> str:
    words = {w.lower() for w in m.group("name").split()}
    if words & (_NOT_NAMES | _HEADING_WORDS):
        return m.group(0)
    return m.group(0).replace(m.group("name"), NAME, 1)


def _redact_phone(m: re.Match[str]) -> str:
    digits = sum(ch.isdigit() for ch in m.group(0))
    return PHONE if 9 <= digits <= 15 else m.group(0)


def _redact_name(m: re.Match[str]) -> str:
    name = m.group("name")
    first = name.split()[0].lower()
    if first in _NOT_NAMES or not name[0].isupper():
        return m.group(0)
    return f"{m.group('label')}{NAME}"


def redact(text: str | None) -> str:
    """Return `text` with personal contact data replaced by tokens. None → ''."""
    if not text:
        return ""
    out = _EMAIL_RE.sub(EMAIL, text)
    out = _OBFUSCATED_EMAIL_RE.sub(EMAIL, out)
    for rx in _LINK_RES:
        out = rx.sub(HANDLE, out)
    out = _HANDLE_RE.sub(HANDLE, out)
    out = _PHONE_CANDIDATE_RE.sub(_redact_phone, out)
    # Name labels are matched case-insensitively, but names must start with a capital letter.
    out = _NAME_RE.sub(_redact_name, out)
    out = _SIGNATURE_RE.sub(_redact_signature, out)
    return out


def contains_pii(text: str | None) -> bool:
    """Cheap check used by tests and asset checks: would `redact` change anything?"""
    return bool(text) and redact(text) != text
