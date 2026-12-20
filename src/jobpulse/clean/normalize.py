"""Text normalisation: HTML → plain text, whitespace, language detection.

HTML conversion keeps list structure as "- " bullets and paragraph breaks, because the chunker
(Phase 6) splits on section headings and the LLM reads requirements lists better that way.
Stdlib `html.parser` is enough for feed HTML and avoids a heavy dependency.

Language detection is a transparent heuristic, not a model: we only need uk / ru / en / de
(sources are Ukrainian boards and EU APIs). Ukrainian and Russian share Cyrillic but each has
letters the other lacks (і ї є ґ vs ы э ъ ё); English vs German is decided by umlauts/ß and
stop words. See ADR 0003 for why not lingua / fastText.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_BLOCK_TAGS = frozenset(
    [
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "table",
        "tr",
        "blockquote",
        "pre",
    ]
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


_SPACES_RE = re.compile(r"[ \t  -​  　]+")
_MANY_NEWLINES_RE = re.compile(r"\n{3,}")
_BULLET_CHARS_RE = re.compile(r"^\s*[•●▪◦·*–—]\s+", re.MULTILINE)


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return normalize_whitespace("".join(parser.parts))


def clean_inline(text: str | None) -> str | None:
    """Single-line field (title, company): decode leftover HTML entities, collapse spaces.

    Some feeds escape twice (DOU titles arrive as `&amp;amp;`), so after the feed parser one
    `&amp;` is still left; decoding until stable fixes that without touching literal text.
    """
    if text is None:
        return None
    for _ in range(3):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    return _SPACES_RE.sub(" ", text.replace("\n", " ")).strip()


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _BULLET_CHARS_RE.sub("- ", text)
    lines = [_SPACES_RE.sub(" ", line).strip() for line in text.split("\n")]
    # Drop bullets that ended up empty.
    lines = [line for line in lines if line not in ("-", "- ")]
    text = "\n".join(lines)
    return _MANY_NEWLINES_RE.sub("\n\n", text).strip()


_UK_ONLY = frozenset("іїєґІЇЄҐ")
_RU_ONLY = frozenset("ыэъёЫЭЪЁ")
_DE_CHARS = frozenset("äöüßÄÖÜ")
_EN_WORDS = re.compile(r"\b(the|and|with|you|we|our|for|will|are|of)\b", re.IGNORECASE)
_DE_WORDS = re.compile(r"\b(und|der|die|das|wir|mit|für|sie|ist|bei|ein|eine)\b", re.IGNORECASE)


def detect_lang(text: str) -> str:
    """Return 'uk' | 'ru' | 'en' | 'de' | 'other'."""
    cyr = sum("а" <= ch.lower() <= "я" or ch in _UK_ONLY or ch in "ёЁ" for ch in text)
    lat = sum("a" <= ch.lower() <= "z" for ch in text)
    if cyr == 0 and lat == 0:
        return "other"
    # Tech terms are written in Latin inside Cyrillic texts, so Cyrillic wins at 30%.
    if cyr >= 0.3 * (cyr + lat):
        uk = sum(ch in _UK_ONLY for ch in text)
        ru = sum(ch in _RU_ONLY for ch in text)
        return "ru" if ru > uk else "uk"
    de = sum(ch in _DE_CHARS for ch in text) + 2 * len(_DE_WORDS.findall(text))
    en = 2 * len(_EN_WORDS.findall(text))
    return "de" if de > en else "en"
