-- Runs once, on first start of an empty data volume (docker-entrypoint-initdb.d).
-- Schemas: raw_* are created by dlt per source; core = cleaned, versioned data;
-- analytics = dbt; dagster = Dagster run/event storage.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE SCHEMA IF NOT EXISTS dagster;
