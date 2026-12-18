-- core.vacancies: one row per vacancy per source (grain), PK vacancy_id = sha256(source:item_id).
-- Text here is PII-redacted; raw text only lives in raw_<source>.jobs.
CREATE SCHEMA IF NOT EXISTS core;

CREATE TABLE IF NOT EXISTS core.vacancies (
    vacancy_id             text PRIMARY KEY,
    source                 text NOT NULL,
    source_item_id         text NOT NULL,
    source_url             text NOT NULL,
    title                  text NOT NULL,
    company                text,
    location_raw           text,
    region                 text NOT NULL CHECK (region IN ('UA', 'EU_REMOTE', 'OTHER')),
    is_remote              boolean,
    source_tags            jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_salary_min      numeric,
    source_salary_max      numeric,
    source_salary_currency text,
    source_salary_period   text,
    published_at           timestamptz NOT NULL,
    first_seen_at          timestamptz NOT NULL,
    last_seen_at           timestamptz NOT NULL,
    description_clean      text NOT NULL,
    text_completeness      text NOT NULL CHECK (text_completeness IN ('full', 'summary')),
    lang                   text NOT NULL CHECK (lang IN ('uk', 'ru', 'en', 'de', 'other')),
    content_hash           text NOT NULL,
    dedup_key              text NOT NULL,
    dup_group_id           text,
    is_canonical           boolean NOT NULL DEFAULT true,
    archived_at            timestamptz,
    updated_at             timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, source_item_id)
);

CREATE INDEX IF NOT EXISTS vacancies_published_at_idx ON core.vacancies (published_at);
CREATE INDEX IF NOT EXISTS vacancies_content_hash_idx ON core.vacancies (content_hash);
CREATE INDEX IF NOT EXISTS vacancies_dedup_key_trgm_idx
    ON core.vacancies USING gin (dedup_key gin_trgm_ops);
