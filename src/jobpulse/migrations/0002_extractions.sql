-- core.extractions: one row per (vacancy, text version, prompt version, model). Append-only:
-- a new prompt or model writes new rows; only a failed/invalid row may be retried in place.
CREATE TABLE IF NOT EXISTS core.extractions (
    vacancy_id     text NOT NULL REFERENCES core.vacancies (vacancy_id) ON DELETE CASCADE,
    content_hash   text NOT NULL,
    prompt_version text NOT NULL,
    model_id       text NOT NULL,
    provider       text NOT NULL,
    payload        jsonb,
    status         text NOT NULL CHECK (status IN ('ok', 'invalid', 'failed')),
    attempts       integer NOT NULL CHECK (attempts >= 0),
    error          text,
    extracted_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (vacancy_id, content_hash, prompt_version, model_id),
    CHECK ((status = 'ok') = (payload IS NOT NULL))
);
-- Cache lookups by text version regardless of vacancy (cross-source duplicates share text).
CREATE INDEX IF NOT EXISTS extractions_cache_idx
    ON core.extractions (content_hash, prompt_version, model_id) WHERE status = 'ok';

-- Normalised skills of each extraction (taxonomy match), recomputed without LLM calls.
CREATE TABLE IF NOT EXISTS core.extraction_skills (
    vacancy_id     text NOT NULL,
    content_hash   text NOT NULL,
    prompt_version text NOT NULL,
    model_id       text NOT NULL,
    raw_skill      text NOT NULL,
    skill_id       text,
    match_method   text NOT NULL CHECK (match_method IN ('exact', 'fuzzy', 'unmapped')),
    match_score    real NOT NULL,
    PRIMARY KEY (vacancy_id, content_hash, prompt_version, model_id, raw_skill),
    FOREIGN KEY (vacancy_id, content_hash, prompt_version, model_id)
        REFERENCES core.extractions ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS core.skill_unmapped (
    raw_skill_key text PRIMARY KEY,
    example       text NOT NULL,
    n_vacancies   integer NOT NULL,
    first_seen    timestamptz NOT NULL,
    last_seen     timestamptz NOT NULL
);

-- core.llm_calls: one row per LLM / embedding call, including cache hits (0 tokens).
CREATE TABLE IF NOT EXISTS core.llm_calls (
    call_id        uuid PRIMARY KEY,
    vacancy_id     text,
    purpose        text NOT NULL CHECK (purpose IN ('extract', 'answer', 'judge', 'embed')),
    provider       text NOT NULL,
    model_id       text NOT NULL,
    prompt_version text,
    attempt        integer NOT NULL DEFAULT 1,
    status         text NOT NULL CHECK (status IN ('ok', 'invalid', 'error', 'cache_hit')),
    input_tokens   integer NOT NULL DEFAULT 0,
    output_tokens  integer NOT NULL DEFAULT 0,
    latency_ms     integer NOT NULL DEFAULT 0,
    est_cost_usd   numeric(12, 6),
    cache_hit      boolean NOT NULL DEFAULT false,
    error          text,
    trace_id       text,
    run_id         text,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS llm_calls_created_idx ON core.llm_calls (created_at);
CREATE INDEX IF NOT EXISTS llm_calls_vacancy_idx ON core.llm_calls (vacancy_id);
