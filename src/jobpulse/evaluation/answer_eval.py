"""RAG answer evaluation: deterministic checks on real answers, extractive vs local LLM.

    python -m jobpulse.evaluation.answer_eval --prompts answer_v1 answer_v2

Question sets: `golden` (28 tool-name questions, used while writing answer_v2), `heldout` (the 20
meaning-level queries of the embedding benchmark, not looked at while writing it) and `stats`
(10 questions the marts answer; no relevance labels). The statistics guard of `ask()` is off here:
the model itself is scored, not the template that replaces a wrong answer.
Runs every question through the production `ask()` path and scores each answer without a
judge model. A 7B model grading its own answers is weak evidence, so everything here can be
recomputed by hand from the report:

- answered: share of questions not refused, among those whose retrieved context holds at least one
  relevant vacancy (refusing when nothing relevant was retrieved is the right behaviour);
- grounded: at least one valid citation and no invented [n] (they are stripped, but counted);
- cited sentences: share of claim sentences that carry a citation;
- cited relevant: share of cited vacancies relevant to the question (golden rule / judged ids; ids
  were judged on an older snapshot, so newer relevant vacancies count as misses there);
- numbers in context: share of numbers in the answer that occur in the prompt context;
- right company: list lines that name a company cite a vacancy of that company, not another one;
- statistics right: questions with an [S1] block answered with only the right percentages;
- same language: script-level check that the answer is in the language of the question.

These catch missing citations, off-topic sources and invented figures. They do NOT prove that a
cited sentence says what its source says; that needs a human or a stronger judge.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from jobpulse.clean.pii import contains_pii
from jobpulse.config import Settings, get_settings
from jobpulse.embeddings.embedder import (
    Embedder,
    build_embedder,
    precompute_queries,
)
from jobpulse.evaluation.rag_fixture import GOLDEN_FULL, read_jsonl, rule_matches
from jobpulse.extraction.prompts import load_prompt
from jobpulse.logging import configure_logging, get_logger
from jobpulse.retrieval.filters import Filters
from jobpulse.retrieval.rag import (
    CONTEXT_CHARS,
    PROMPT_PACKAGE,
    Answer,
    SkillCount,
    Stats,
    ask,
    claim_sentences,
    detect_language,
    is_refusal,
    statistic_errors,
)

log = get_logger(__name__)

REPORTS = Path("evaluation/reports")
DOC = Path("docs/evaluation.md")
# Finished answers of an interrupted run (a 7B model on a busy laptop); removed when it completes.
PARTIAL = Path("data/answer_eval_partial.jsonl")
START, END = "<!-- ANSWERS:START -->", "<!-- ANSWERS:END -->"
HELDOUT = Path("evaluation/golden/embed_benchmark.jsonl")
STATS = Path("evaluation/golden/stats_questions.jsonl")
SETS = {"golden": GOLDEN_FULL, "heldout": HELDOUT, "stats": STATS}

_CITE = re.compile(r"\[(?:S\d+|\d+)\]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_LIST_MARKER = re.compile(r"^\s*\d+[.)]\s+", re.M)

CONTEXT_SQL = """
SELECT c.chunk_id, c.vacancy_id, c.text, v.title, v.company, v.region, v.published_at,
       v.description_clean
FROM core.chunks c JOIN core.vacancies v ON v.vacancy_id = c.vacancy_id
WHERE c.chunk_id = ANY(%s)
"""


def numbers(text: str) -> list[str]:
    """Numbers as written, ignoring citation markers and "1." list markers."""
    return _NUMBER.findall(_LIST_MARKER.sub("", _CITE.sub(" ", text)))


def number_support(answer: str, context: str) -> tuple[int, int]:
    """(numbers found in the context, numbers in the answer)."""
    known = set(_NUMBER.findall(context))
    found = numbers(answer)
    return sum(n in known for n in found), len(found)


def stats_context(stats: dict[str, Any] | None) -> str:
    """The figures the prompt's [S1] block shows, in the format the model saw them."""
    if stats is None:
        return ""
    skills = [*stats["top_skills"], *stats["baseline_top"]]
    return " ".join(
        [str(stats["n_vacancies"]), str(stats["baseline_n"] or ""), stats["window_start"],
         stats["window_end"], *(f"{s['skill']} {s['n']} ({s['share']:.0%})" for s in skills)]
    )  # fmt: skip


def in_language(text: str, lang: str) -> bool:
    """Script-level check. Titles and tool names stay as written, so an English answer may hold
    some Cyrillic (a company name) and a uk/ru answer a lot of Latin; it still needs Cyrillic
    prose without the other language's letters dominating. CJK means the model drifted."""
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", text):
        return False
    letters = [ch for ch in text.lower() if ch.isalpha()]
    cyrillic = sum("\u0400" <= ch <= "\u04ff" for ch in letters)
    if lang == "en":
        return cyrillic < 0.2 * len(letters)
    uk, ru = (sum(ch in marks for ch in letters) for marks in ("іїєґ", "ыэёъ"))
    return cyrillic > 0 and (uk >= ru if lang == "uk" else ru >= uk)


def attributions(answer: Answer, rows: Iterable[dict[str, Any]]) -> tuple[int, int]:
    """(right, all) citations on list lines that name a company from the context. Companies match
    by their first word: models shorten "Codebridge Technology, Inc." to "Codebridge"."""

    def first_word(company: str | None) -> str:
        words = re.findall(r"\w{3,}", (company or "").lower())
        return words[0] if words else ""

    companies = {first_word(r["company"]) for r in rows} - {""}
    by_n = {c["n"]: first_word(c["company"]) for c in answer.citations}
    right = total = 0
    for line in answer.answer.splitlines():
        named = companies & set(re.findall(r"\w{3,}", line.lower()))
        if not line.lstrip().startswith("-") or not named:
            continue
        cited = [by_n[int(n)] for n in re.findall(r"\[(\d+)\]", line) if by_n.get(int(n))]
        total += len(cited)
        right += sum(c in named for c in cited)
    return right, total


def statistics_right(answer: Answer, context: str) -> bool | None:
    """None when the question had no statistics block."""
    if answer.stats is None or not answer.stats["top_skills"]:
        return None
    st = answer.stats
    stats = Stats(
        **{
            **{k: v for k, v in st.items() if k != "small_sample"},
            "top_skills": [SkillCount(**s) for s in st["top_skills"]],
            "baseline_top": [SkillCount(**s) for s in st["baseline_top"]],
        }
    )
    return not is_refusal(answer.answer) and not statistic_errors(answer.answer, stats, context)


def is_relevant(question: dict[str, Any], row: dict[str, Any]) -> bool:
    if "relevance_rule" in question:
        return rule_matches(
            question["relevance_rule"], {**row, "snippet": row["description_clean"]}
        )
    return row["vacancy_id"] in question.get("relevant_vacancy_ids", [])


def score_answer(
    answer: Answer, question: dict[str, Any], context_rows: Iterable[dict[str, Any]]
) -> dict[str, Any]:
    rows = list(context_rows)
    context = "\n".join(
        f"{r['title']} {r['company'] or ''} {r['published_at']:%Y-%m-%d} {r['text'][:CONTEXT_CHARS]}"
        for r in rows
    )
    relevant = {r["vacancy_id"] for r in rows if is_relevant(question, r)}
    cited = {c["vacancy_id"] for c in answer.citations}
    supported, total = number_support(
        answer.answer, f"{answer.question}\n{stats_context(answer.stats)}\n{context}"
    )
    claims = claim_sentences(answer.answer)
    right, attributed = attributions(answer, rows)
    return {
        "answered": not is_refusal(answer.answer),
        "grounded": bool(answer.citation_check["grounded"]),
        "invalid_citations": len(answer.citation_check["invalid"]),
        "claims": len(claims),
        "claims_cited": sum(1 for s in claims if _CITE.search(s)),
        "cited": len(cited),
        "cited_relevant": len(cited & relevant),
        "context_relevant": len(relevant),
        "numbers": total,
        "numbers_supported": supported,
        "attributed": attributed,
        "attributed_right": right,
        "statistics_right": statistics_right(answer, context),
        "same_language": in_language(answer.answer, detect_language(answer.question)),
        "latency_ms": answer.latency_ms,
        "input_tokens": answer.input_tokens,
        "output_tokens": answer.output_tokens,
    }


def _ratio(rows: list[dict[str, Any]], num: str, den: str) -> float | None:
    d = sum(r[den] for r in rows)
    return sum(r[num] for r in rows) / d if d else None


def summarize_answers(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Shares over questions; citation, relevance and number shares pool all answered rows."""
    n = len(rows)
    if n == 0:
        return {"n": 0}
    done = [r for r in rows if r["answered"]]
    answerable = [r for r in rows if r["context_relevant"]]
    with_stats = [r["statistics_right"] for r in rows if r["statistics_right"] is not None]
    latency = sorted(r["latency_ms"] for r in rows)
    return {
        "n": n,
        "n_answerable": len(answerable),
        "answered": sum(r["answered"] for r in answerable) / len(answerable)
        if answerable
        else None,
        "grounded": sum(r["grounded"] for r in done) / len(done) if done else None,
        "invalid_citations": sum(r["invalid_citations"] for r in rows),
        "claims_cited": _ratio(done, "claims_cited", "claims"),
        "cited_relevant": _ratio(done, "cited_relevant", "cited") if answerable else None,
        "right_company": _ratio(done, "attributed_right", "attributed"),
        "n_attributed": sum(r["attributed"] for r in done),
        "statistics_right": sum(with_stats),
        "n_statistics": len(with_stats),
        "numbers_in_context": _ratio(done, "numbers_supported", "numbers"),
        "n_numbers": sum(r["numbers"] for r in done),
        "same_language": sum(r["same_language"] for r in done) / len(done) if done else None,
        "latency_ms_median": latency[n // 2],
        "input_tokens_mean": round(sum(r["input_tokens"] for r in rows) / n),
        "output_tokens_mean": round(sum(r["output_tokens"] for r in rows) / n),
    }


def evaluate_answers(
    settings: Settings,
    embedder: Embedder,
    questions: list[dict[str, Any]],
    *,
    partial: Path | None = None,
) -> dict[str, Any]:
    """Answers and scores for the answerer that `settings` selects (rules = extractive).

    With `partial`, each scored answer is appended there and reused by the next run."""
    variant = (
        f"{settings.llm_provider}:{load_prompt(settings.answer_prompt, PROMPT_PACKAGE).version}"
    )
    saved = read_jsonl(partial) if partial and partial.exists() else []
    done = {r["key"]: r for r in saved}
    rows: list[dict[str, Any]] = []
    with psycopg.connect(settings.database_url, autocommit=True, row_factory=dict_row) as conn:
        for g in questions:
            key = f"{variant}|{g['id']}"
            if key not in done:
                a = ask(
                    g["question"], settings=settings, embedder=embedder,
                    filters=Filters(**g.get("filters", {})), run_id="answer-eval",
                    guard_statistics=False,
                )  # fmt: skip
                if contains_pii(a.answer):
                    raise RuntimeError(f"{g['id']}: answer contains contact details")
                ids = [r["chunk_id"] for r in a.retrieval]
                context = conn.execute(CONTEXT_SQL, (ids,)).fetchall()
                done[key] = {
                    "key": key, "model": a.model_id, "prompt": a.prompt_version, "id": g["id"],
                    "lang": g["lang"], **score_answer(a, g, context), "answer": a.answer,
                }  # fmt: skip
                if partial:
                    with partial.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(done[key], ensure_ascii=False) + "\n")
                log.info("answer_scored", id=g["id"], variant=variant, latency_ms=a.latency_ms)
            rows.append(done[key])
    model, prompt = (rows[0]["model"], rows[0]["prompt"]) if rows else ("", "")
    answers = [{k: v for k, v in r.items() if k not in {"key", "model", "prompt"}} for r in rows]
    return {
        "model": model, "prompt": prompt, "summary": summarize_answers(rows), "answers": answers,
    }  # fmt: skip


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def markdown(report: dict[str, Any]) -> str:
    lines = [
        "| questions | answerer | answered | grounded | invented [n] | sentences cited "
        "| cited relevant | right company | statistics right | same language | median latency |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        m = r["summary"]
        name = r["model"] if r["model"] == r["prompt"] else f"{r['model']}, {r['prompt']}"
        lines.append(
            f"| {r['set']} ({m['n']}) | {name} | {_pct(m['answered'])} of {m['n_answerable']} | {_pct(m['grounded'])} "
            f"| {m['invalid_citations']} | {_pct(m['claims_cited'])} | {_pct(m['cited_relevant'])} "
            f"| {_pct(m['right_company'])} of {m['n_attributed']} "
            f"| {m['statistics_right']} of {m['n_statistics']} | {_pct(m['same_language'])} "
            f"| {m['latency_ms_median'] / 1000:.1f} s |"
        )
    lines.append(
        f"\n{report['n_vacancies']} vacancies indexed. Generated {report['generated_at']}."
    )
    return "\n".join(lines)


def update_doc(text: str, path: Path = DOC) -> None:
    doc = path.read_text(encoding="utf-8")
    if START in doc and END in doc:
        head, rest = doc.split(START, 1)
        _, tail = rest.split(END, 1)
        path.write_text(f"{head}{START}\n{text}\n{END}{tail}", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic RAG answer evaluation.")
    parser.add_argument("--provider", choices=["ollama", "gemini"], default="ollama")
    parser.add_argument("--prompts", nargs="*", default=["answer_v1", "answer_v2"])
    parser.add_argument("--sets", nargs="+", choices=list(SETS), default=list(SETS))
    parser.add_argument("--limit", type=int, help="first N questions only (no files written)")
    args = parser.parse_args()
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    sets = {
        name: [g for g in read_jsonl(SETS[name]) if name == "stats" or g["relevant_vacancy_ids"]][
            : args.limit
        ]
        for name in args.sets
    }
    embedder = precompute_queries(
        build_embedder(s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size),
        [g["question"] for qs in sets.values() for g in qs],
    )
    partial = PARTIAL if args.limit is None else None
    variants = [s.model_copy(update={"llm_provider": "rules"})]  # no LLM → extractive answerer
    variants += [
        s.model_copy(update={"llm_provider": args.provider, "answer_prompt": p})
        for p in args.prompts
    ]
    results = [
        {"set": name, **evaluate_answers(v, embedder, questions, partial=partial)}
        for name, questions in sets.items()
        for v in variants
    ]
    with psycopg.connect(s.database_url) as conn:
        n = conn.execute("SELECT count(DISTINCT vacancy_id) FROM core.chunks").fetchone()
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "embed_model_id": embedder.model_id,
        "n_vacancies": int(n[0]) if n else 0,
        "results": results,
    }
    md = markdown(report)
    if args.limit is None:
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"answers_{str(report['generated_at'])[:10]}.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        update_doc(md)
        PARTIAL.unlink(missing_ok=True)
    print(md)


if __name__ == "__main__":
    main()
