-- Chunks, embeddings and full-text index for retrieval (ADR 0007).

-- unaccent() is STABLE (it depends on search_path and the dictionary), so it cannot be used in a
-- generated column. Pinning both the function and the dictionary makes this wrapper safe to
-- declare IMMUTABLE (the documented pattern).
CREATE OR REPLACE FUNCTION core.immutable_unaccent(text)
RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$;

CREATE TABLE core.chunks (
    chunk_id         text PRIMARY KEY,           -- sha256(vacancy_id, chunker_version, chunk_index)
    vacancy_id       text NOT NULL REFERENCES core.vacancies (vacancy_id) ON DELETE CASCADE,
    content_hash     text NOT NULL,              -- vacancy text version the chunk came from
    chunker_version  text NOT NULL,
    chunk_index      integer NOT NULL,
    kind             text NOT NULL CHECK (kind IN ('section', 'card')),
    section          text NOT NULL,
    title_line       text NOT NULL,
    text             text NOT NULL,
    chunk_hash       text NOT NULL,              -- sha256(title_line, text): embedding cache key
    embedding        vector(1024),
    embed_model_id   text,
    embedded_at      timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('simple', core.immutable_unaccent(title_line)), 'A')
        || setweight(to_tsvector('simple', core.immutable_unaccent(text)), 'B')
    ) STORED,
    UNIQUE (vacancy_id, chunker_version, chunk_index),
    CHECK ((embedding IS NULL) = (embed_model_id IS NULL))
);

CREATE INDEX chunks_vacancy_idx ON core.chunks (vacancy_id);
CREATE INDEX chunks_tsv_idx ON core.chunks USING gin (tsv);
-- HNSW: no training step, good recall at low latency, index stays valid as rows are added
-- (IVFFlat needs data up front to pick centroids and degrades as data drifts).
CREATE INDEX chunks_embedding_hnsw_idx ON core.chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- Embeddings keyed by (chunk text, model): re-chunking or a vacancy re-post with the same
-- text never pays for the same embedding twice.
CREATE TABLE core.embedding_cache (
    chunk_hash      text NOT NULL,
    embed_model_id  text NOT NULL,
    embedding       vector(1024) NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_hash, embed_model_id)
);
