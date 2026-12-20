-- Read-only role for the API and the MCP server (Phase 8).
-- jobpulse_reader holds the grants; a login role (jobpulse_api, password from API_DB_PASSWORD)
-- is created by `python -m jobpulse.migrate` because a password does not belong in a SQL file.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'jobpulse_reader') THEN
        CREATE ROLE jobpulse_reader NOLOGIN;
    END IF;
END
$$;

CREATE SCHEMA IF NOT EXISTS analytics;
GRANT USAGE ON SCHEMA core, analytics TO jobpulse_reader;
-- Search and RAG read chunks and vacancies; nothing from raw_* (un-redacted text) is readable.
GRANT SELECT ON core.vacancies, core.chunks TO jobpulse_reader;
-- /ask records its embedding + answer calls (cost/latency accounting), nothing else is written.
GRANT INSERT ON core.llm_calls TO jobpulse_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO jobpulse_reader;
-- dbt (running as the owner) recreates mart tables on every build: keep them readable.
ALTER DEFAULT PRIVILEGES IN SCHEMA analytics GRANT SELECT ON TABLES TO jobpulse_reader;
