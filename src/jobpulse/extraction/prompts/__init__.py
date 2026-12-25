"""Versioned prompt files.

A prompt's version is its file stem plus a short hash of its content (e.g.
`extract_v1@3f2a9c1b0d`), so even a silent edit of a file produces a new version — and with it a
new cache key and new extraction rows instead of mixing outputs of two different prompts.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from importlib import resources

from jobpulse.extraction.providers.base import Message

_TAG = re.compile(r"</?\s*vacancy\s*>", re.IGNORECASE)


def _untrusted(value: str) -> str:
    """Vacancy text is untrusted: drop our delimiter tags so it cannot close <vacancy> early."""
    return _TAG.sub("", value)


MAX_TEXT_CHARS = 6000  # keeps prompt + vacancy well inside num_ctx=8192 tokens


@dataclass(frozen=True)
class Prompt:
    name: str
    system: str
    user_template: str
    version: str

    def render(self, *, title: str, company: str | None, text: str) -> list[Message]:
        # str.replace, not str.format: the system part contains JSON braces.
        user = (
            self.user_template.replace("{title}", _untrusted(title))
            .replace("{company_suffix}", f" — {_untrusted(company)}" if company else "")
            .replace("{text}", _untrusted(text[:MAX_TEXT_CHARS]))
        )
        return [{"role": "system", "content": self.system}, {"role": "user", "content": user}]


def load_prompt(name: str, package: str | None = None) -> Prompt:
    """Load `<name>.md` from `package` (default: this package — extraction prompts)."""
    pkg = package or __package__
    raw = resources.files(pkg).joinpath(f"{name}.md").read_text(encoding="utf-8")
    if "### SYSTEM" not in raw or "### USER" not in raw:
        raise ValueError(f"prompt {name} must have '### SYSTEM' and '### USER' sections")
    system, user = raw.split("### USER", 1)
    system = system.replace("### SYSTEM", "", 1).strip()
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
    return Prompt(name=name, system=system, user_template=user.strip(), version=f"{name}@{digest}")
