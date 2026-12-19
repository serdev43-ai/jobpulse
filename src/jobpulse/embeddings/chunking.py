"""Section-aware chunking of vacancies (docs/chunking.md).

A vacancy becomes:
- section chunks: the description split at detected headings (Requirements, Responsibilities,
  Nice to have, We offer, About ... in en/uk/ru/de), small sections merged, long ones split at
  sentence boundaries to ~350 tokens with ~50 tokens of overlap;
- one card chunk: title, normalised skills, seniority, remote policy, salary — for
  skill-centric questions that the prose answers only implicitly.

Every chunk starts with a header line "<title> | <company> | <region> | <seniority> | <date>"
so a chunk is self-describing once it is cut out of its vacancy.

Sizes are in characters: 4 chars ≈ 1 bge-m3 token, measured on our data (median 4.5 for
English, 3.9 for Ukrainian), so 1400 chars stays under ~360 tokens in either language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from jobpulse.clean.hashing import sha256_hex

CHUNKER_VERSION = "sections_v1"
CHARS_PER_TOKEN = 4
MAX_TOKENS = 350
OVERLAP_TOKENS = 50
MIN_SECTION_TOKENS = 60
MAX_CHARS = MAX_TOKENS * CHARS_PER_TOKEN
OVERLAP_CHARS = OVERLAP_TOKENS * CHARS_PER_TOKEN
MIN_SECTION_CHARS = MIN_SECTION_TOKENS * CHARS_PER_TOKEN

# Canonical section → heading variants (lower-case, matched at line start).
SECTION_HEADINGS: dict[str, tuple[str, ...]] = {
    "requirements": (
        "requirements",
        "required skills",
        "qualifications",
        "what we expect",
        "what you bring",
        "what you'll need",
        "what you need",
        "who you are",
        "must have",
        "your profile",
        "skills and experience",
        "вимоги",
        "необхідні навички",
        "що ми очікуємо",
        "ми очікуємо",
        "очікуємо від тебе",
        "требования",
        "что мы ожидаем",
        "мы ожидаем",
        "anforderungen",
        "dein profil",
        "ihr profil",
        "das bringst du mit",
    ),
    "responsibilities": (
        "responsibilities",
        "key responsibilities",
        "what you will do",
        "what you'll do",
        "your tasks",
        "your role",
        "the role",
        "duties",
        "обов'язки",
        "обов’язки",
        "що потрібно робити",
        "твої задачі",
        "задачі",
        "обязанности",
        "что нужно делать",
        "задачи",
        "aufgaben",
        "deine aufgaben",
        "ihre aufgaben",
    ),
    "nice_to_have": (
        "nice to have",
        "nice-to-have",
        "would be a plus",
        "will be a plus",
        "bonus points",
        "preferred qualifications",
        "буде плюсом",
        "буде перевагою",
        "бажано",
        "будет плюсом",
        "будет преимуществом",
        "желательно",
        "wünschenswert",
    ),
    "offer": (
        "we offer",
        "what we offer",
        "benefits",
        "perks",
        "why join us",
        "why us",
        "ми пропонуємо",
        "що ми пропонуємо",
        "пропонуємо",
        "мы предлагаем",
        "что мы предлагаем",
        "предлагаем",
        "wir bieten",
        "das bieten wir",
        "benefits",
    ),
    "about": (
        "about us",
        "about the company",
        "about the role",
        "about the project",
        "about",
        "who we are",
        "company description",
        "project description",
        "про компанію",
        "про проєкт",
        "про проект",
        "о компании",
        "о проекте",
        "über uns",
    ),
}

_HEADING_LOOKUP = sorted(
    ((v, k) for k, variants in SECTION_HEADINGS.items() for v in variants),
    key=lambda p: -len(p[0]),
)
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")


@dataclass(frozen=True)
class VacancyDoc:
    vacancy_id: str
    content_hash: str
    title: str
    company: str | None
    region: str
    published_at: datetime
    description: str
    seniority: str = "unknown"
    remote_policy: str = "unknown"
    skills: tuple[str, ...] = ()
    salary: str | None = None


@dataclass(frozen=True)
class Chunk:
    vacancy_id: str
    content_hash: str
    chunk_index: int
    kind: str  # section | card
    section: str
    title_line: str
    text: str
    chunker_version: str = CHUNKER_VERSION
    chunk_hash: str = field(init=False)
    chunk_id: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "chunk_hash", sha256_hex(self.title_line, self.text))
        object.__setattr__(
            self,
            "chunk_id",
            sha256_hex(self.vacancy_id, self.chunker_version, str(self.chunk_index)),
        )

    @property
    def embed_text(self) -> str:
        """What the embedder sees: header line + text."""
        return f"{self.title_line}\n{self.text}"


def title_line(doc: VacancyDoc) -> str:
    parts = [
        doc.title.strip(),
        (doc.company or "company n/a").strip(),
        doc.region,
        doc.seniority,
        doc.published_at.date().isoformat(),
    ]
    return " | ".join(parts)


def detect_heading(line: str) -> str | None:
    """Canonical section if `line` is a heading: short, starts with a known variant."""
    text = line.strip().strip("#*•-–— ").lower().replace("’", "'")
    if not text or len(text) > 60 or len(text.split()) > 6 or text.endswith((".", ",")):
        return None
    for variant, section in _HEADING_LOOKUP:
        if text == variant or (text.startswith(variant) and not text[len(variant) :][:1].isalnum()):
            rest = text[len(variant) :].strip(" :.-–—")
            if len(rest) <= 25:  # "Requirements:" / "Вимоги до кандидата" — not a sentence
                return section
    return None


def split_sections(text: str) -> list[tuple[str, str]]:
    """[(section, body)], preamble before the first heading is 'intro'."""
    sections: list[tuple[str, list[str]]] = [("intro", [])]
    for line in text.splitlines():
        heading = detect_heading(line)
        if heading is not None:
            sections.append((heading, []))
        else:
            sections[-1][1].append(line)
    out = [(name, "\n".join(lines).strip()) for name, lines in sections]
    return [(name, body) for name, body in out if body]


def _merge_small(sections: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for name, body in sections:
        if merged and (len(body) < MIN_SECTION_CHARS or len(merged[-1][1]) < MIN_SECTION_CHARS):
            prev_name, prev_body = merged[-1]
            if len(prev_body) + len(body) + 1 <= MAX_CHARS:
                merged[-1] = (
                    f"{prev_name}+{name}" if prev_name != name else name,
                    f"{prev_body}\n{body}",
                )
                continue
        merged.append((name, body))
    return merged


def split_long(body: str, max_chars: int = MAX_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Split at sentence/line boundaries into pieces ≤ max_chars, repeating ~`overlap` chars."""
    if len(body) <= max_chars:
        return [body]
    sentences = [s.strip() for s in _SENTENCE_END.split(body) if s and s.strip()]
    pieces: list[str] = []
    current: list[str] = []
    for sentence in sentences:
        while len(sentence) > max_chars:  # a single run-on "sentence": hard cut
            head, sentence = sentence[:max_chars], sentence[max_chars - overlap :]
            if current:
                pieces.append(" ".join(current))
                current = []
            pieces.append(head)
        if current and len(" ".join([*current, sentence])) > max_chars:
            pieces.append(" ".join(current))
            tail: list[str] = []
            for s in reversed(current):  # carry whole sentences up to `overlap` chars
                if len(" ".join([s, *tail])) > overlap:
                    break
                tail.insert(0, s)
            current = tail
        current.append(sentence)
    if current:
        pieces.append(" ".join(current))
    return pieces


def card_text(doc: VacancyDoc) -> str:
    lines = [
        f"Role: {doc.title}",
        f"Skills: {', '.join(doc.skills) if doc.skills else 'not extracted'}",
        f"Seniority: {doc.seniority}",
        f"Remote policy: {doc.remote_policy}",
        f"Salary: {doc.salary or 'not stated'}",
    ]
    return "\n".join(lines)


def chunk_vacancy(doc: VacancyDoc) -> list[Chunk]:
    header = title_line(doc)
    chunks: list[Chunk] = []
    sections = _merge_small(split_sections(doc.description))
    for section, body in sections:
        for piece in split_long(body):
            chunks.append(
                Chunk(
                    doc.vacancy_id, doc.content_hash, len(chunks), "section", section, header, piece
                )
            )
    chunks.append(
        Chunk(doc.vacancy_id, doc.content_hash, len(chunks), "card", "card", header, card_text(doc))
    )
    return chunks
