"""Map raw skill strings ("PySpark", "k8s", "MS SQL") to canonical skills from the seed CSV.

Order: normalise → exact alias match → fuzzy match (rapidfuzz ratio ≥ threshold, only for
keys of 4+ characters, because short strings like "R" or "Go" fuzz-match anything) → unmapped.
Unmapped skills are collected in core.skill_unmapped for periodic taxonomy review.

Decisions documented in the CSV itself: PySpark/Spark SQL → Apache Spark; MS SQL/MSSQL →
SQL Server; ADF → Azure Data Factory; GCP/Google Cloud → Google Cloud; k8s/EKS/AKS/GKE →
Kubernetes; Presto → Trino.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

_VERSION_SUFFIX = re.compile(r"(\s+v?\d+(\.\d+)*(\.x)?\+?|\s+\(.*\))$", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\s_\-]+")


@dataclass(frozen=True)
class Skill:
    skill_id: str
    canonical_name: str
    category: str
    is_ai_skill: bool


@dataclass(frozen=True)
class Match:
    raw: str
    skill_id: str | None
    method: str  # exact | fuzzy | unmapped
    score: float


def normalize_key(raw: str) -> str:
    key = raw.strip().lower()
    key = _VERSION_SUFFIX.sub("", key)
    key = _SEPARATORS.sub(" ", key)
    return key.strip(" .,;:!?'\"")


class Taxonomy:
    def __init__(self, skills: dict[str, Skill], aliases: dict[str, str], threshold: float) -> None:
        self.skills = skills
        self.aliases = aliases
        self.threshold = threshold
        self._choices = list(aliases)

    @classmethod
    def from_csv(cls, path: str | Path, threshold: float = 92.0) -> Taxonomy:
        skills: dict[str, Skill] = {}
        aliases: dict[str, str] = {}
        with Path(path).open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sid = row["skill_id"]
                skills[sid] = Skill(
                    sid, row["canonical_name"], row["category"], row["is_ai_skill"] == "true"
                )
                names = [row["canonical_name"], sid, *(row["aliases"] or "").split("|")]
                for name in names:
                    key = normalize_key(name)
                    if not key:
                        continue
                    if key in aliases and aliases[key] != sid:
                        raise ValueError(f"alias {key!r} maps to both {aliases[key]} and {sid}")
                    aliases[key] = sid
        return cls(skills, aliases, threshold)

    def match(self, raw: str) -> Match:
        key = normalize_key(raw)
        if not key:
            return Match(raw, None, "unmapped", 0.0)
        if key in self.aliases:
            return Match(raw, self.aliases[key], "exact", 100.0)
        if len(key) >= 4:
            best = process.extractOne(
                key, self._choices, scorer=fuzz.ratio, score_cutoff=self.threshold
            )
            if best is not None:
                choice, score, _ = best
                return Match(raw, self.aliases[choice], "fuzzy", float(score))
        return Match(raw, None, "unmapped", 0.0)

    def canonical(self, raw: str) -> str | None:
        m = self.match(raw)
        return self.skills[m.skill_id].canonical_name if m.skill_id else None


@lru_cache(maxsize=4)
def load_taxonomy(path: str, threshold: float = 92.0) -> Taxonomy:
    return Taxonomy.from_csv(path, threshold)
