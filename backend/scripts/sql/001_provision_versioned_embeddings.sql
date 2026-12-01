-- ==============================================================================
-- Migration: 001_provision_versioned_embeddings.sql
-- Description: Provision partitioned vector storage and provenance registry for RAG pilot.
-- Target Database: company_rag
-- Schema: rag
-- Execution Identity: DBA (rag_admin or rag_embedding_owner)
-- Idempotency: Fully idempotent; safe to re-execute without data loss.
-- ==============================================================================

-- Ensure public schema is on search_path for pgvector operators and types
SET search_path TO rag, public;

-- ------------------------------------------------------------------------------
-- 1. Provenance-Pinned Model Registry
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.embedding_models (
    model_version VARCHAR(64) PRIMARY KEY,
    model_name VARCHAR(128) NOT NULL,
    model_revision_sha CHAR(40) NOT NULL,
    tokenizer_revision_sha CHAR(40) NOT NULL,
    embedding_dim INTEGER NOT NULL,
    max_tokens INTEGER NOT NULL,
    pooling_strategy VARCHAR(32) NOT NULL,
    normalization VARCHAR(32) NOT NULL DEFAULT 'l2',
    query_prefix TEXT NOT NULL DEFAULT '',
    passage_prefix TEXT NOT NULL DEFAULT '',
    preprocessing_version VARCHAR(32) NOT NULL,
    chunk_normalization_version VARCHAR(32) NOT NULL,
    python_version VARCHAR(32) NOT NULL,
    pytorch_version VARCHAR(32) NOT NULL,
    sentence_transformers_version VARCHAR(32) NOT NULL,
    transformers_version VARCHAR(32) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_model_dim_384 CHECK (embedding_dim = 384)
);

ALTER TABLE rag.embedding_models OWNER TO rag_embedding_owner;

-- Enforce strictly ONE active model version globally at any time
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_embedding_model 
ON rag.embedding_models (is_active) 
WHERE is_active = TRUE;

-- ------------------------------------------------------------------------------
-- 2. Partitioned 384-Dimensional Dedicated Embedding Storage
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rag.chunk_embeddings_384 (
    chunk_id BIGINT NOT NULL,
    embedding_version VARCHAR(64) NOT NULL,
    clean_text_sha256 CHAR(64) NOT NULL,
    embedding public.vector(384) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_chunk_embeddings_384 PRIMARY KEY (chunk_id, embedding_version),
    CONSTRAINT fk_chunk_embeddings_chunk FOREIGN KEY (chunk_id)
        REFERENCES rag.text_chunks(chunk_id) ON DELETE CASCADE,
    CONSTRAINT fk_chunk_embeddings_version FOREIGN KEY (embedding_version)
        REFERENCES rag.embedding_models(model_version) ON DELETE RESTRICT
) PARTITION BY LIST (embedding_version);

ALTER TABLE rag.chunk_embeddings_384 OWNER TO rag_embedding_owner;

-- ------------------------------------------------------------------------------
-- 3. Candidate Partitions for the 3 Evaluated Models
-- ------------------------------------------------------------------------------

-- Candidate A: sentence-transformers/all-MiniLM-L6-v2 (Commit: 1110a24)
CREATE TABLE IF NOT EXISTS rag.chunk_embeddings_minilm 
    PARTITION OF rag.chunk_embeddings_384 
    FOR VALUES IN ('minilm_l6_v2_1110a24');

ALTER TABLE rag.chunk_embeddings_minilm OWNER TO rag_embedding_owner;

-- Candidate B: BAAI/bge-small-en-v1.5 (Commit: 5c38ec7)
CREATE TABLE IF NOT EXISTS rag.chunk_embeddings_bge 
    PARTITION OF rag.chunk_embeddings_384 
    FOR VALUES IN ('bge_small_en_v1_5_5c38ec7');

ALTER TABLE rag.chunk_embeddings_bge OWNER TO rag_embedding_owner;

-- Candidate C: intfloat/e5-small-v2 (Commit: ffb93f3)
CREATE TABLE IF NOT EXISTS rag.chunk_embeddings_e5 
    PARTITION OF rag.chunk_embeddings_384 
    FOR VALUES IN ('e5_small_v2_ffb93f3');

ALTER TABLE rag.chunk_embeddings_e5 OWNER TO rag_embedding_owner;

-- ------------------------------------------------------------------------------
-- 4. Local HNSW Cosine Distance Indexes on Each Child Partition
-- ------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS chunk_embeddings_minilm_hnsw_idx
    ON rag.chunk_embeddings_minilm 
    USING hnsw (embedding public.vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS chunk_embeddings_bge_hnsw_idx
    ON rag.chunk_embeddings_bge 
    USING hnsw (embedding public.vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS chunk_embeddings_e5_hnsw_idx
    ON rag.chunk_embeddings_e5 
    USING hnsw (embedding public.vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- ------------------------------------------------------------------------------
-- 5. Seed Model Provenance Registry (Inactive by Default)
-- ------------------------------------------------------------------------------
INSERT INTO rag.embedding_models (
    model_version, model_name, model_revision_sha, tokenizer_revision_sha,
    embedding_dim, max_tokens, pooling_strategy, normalization,
    query_prefix, passage_prefix, preprocessing_version, chunk_normalization_version,
    python_version, pytorch_version, sentence_transformers_version, transformers_version,
    is_active
) VALUES 
(
    'minilm_l6_v2_1110a24',
    'sentence-transformers/all-MiniLM-L6-v2',
    '1110a243fdf4706b3f48f1d95db1a4f5529b4d41',
    '1110a243fdf4706b3f48f1d95db1a4f5529b4d41',
    384,
    256,
    'mean',
    'l2',
    '',
    '',
    'v1.0_strip_json_prefix',
    'v1.0_universal_newline_split',
    '3.10.0',
    '2.2.2+cpu',
    '2.7.0',
    '4.34.1',
    FALSE
),
(
    'bge_small_en_v1_5_5c38ec7',
    'BAAI/bge-small-en-v1.5',
    '5c38ec7c405ec4b44b94cc5a9bb96e735b38267a',
    '5c38ec7c405ec4b44b94cc5a9bb96e735b38267a',
    384,
    512,
    'cls',
    'l2',
    'Represent this sentence for searching relevant passages: ',
    '',
    'v1.0_strip_json_prefix',
    'v1.0_universal_newline_split',
    '3.10.0',
    '2.2.2+cpu',
    '2.7.0',
    '4.34.1',
    FALSE
),
(
    'e5_small_v2_ffb93f3',
    'intfloat/e5-small-v2',
    'ffb93f3bd4047442299a41ebb6fa998a38507c52',
    'ffb93f3bd4047442299a41ebb6fa998a38507c52',
    384,
    512,
    'mean',
    'l2',
    'query: ',
    'passage: ',
    'v1.0_strip_json_prefix',
    'v1.0_universal_newline_split',
    '3.10.0',
    '2.2.2+cpu',
    '2.7.0',
    '4.34.1',
    FALSE
)
ON CONFLICT (model_version) DO UPDATE SET
    model_revision_sha = EXCLUDED.model_revision_sha,
    tokenizer_revision_sha = EXCLUDED.tokenizer_revision_sha,
    max_tokens = EXCLUDED.max_tokens,
    query_prefix = EXCLUDED.query_prefix,
    passage_prefix = EXCLUDED.passage_prefix;

-- ------------------------------------------------------------------------------
-- 6. Role Permissions Configuration
-- ------------------------------------------------------------------------------

-- Ingestion Worker Permissions (INSERT on partitions only; SELECT on registry)
GRANT SELECT ON rag.embedding_models TO rag_embedding_worker;
GRANT SELECT, INSERT ON rag.chunk_embeddings_384 TO rag_embedding_worker;
GRANT SELECT, INSERT ON rag.chunk_embeddings_minilm TO rag_embedding_worker;
GRANT SELECT, INSERT ON rag.chunk_embeddings_bge TO rag_embedding_worker;
GRANT SELECT, INSERT ON rag.chunk_embeddings_e5 TO rag_embedding_worker;

-- Explicit Worker Restrictions: ZERO UPDATE/DELETE on any table; ZERO INSERT on registry
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON rag.embedding_models FROM rag_embedding_worker;
REVOKE UPDATE, DELETE, TRUNCATE ON rag.chunk_embeddings_384 FROM rag_embedding_worker;
REVOKE UPDATE, DELETE, TRUNCATE ON rag.chunk_embeddings_minilm FROM rag_embedding_worker;
REVOKE UPDATE, DELETE, TRUNCATE ON rag.chunk_embeddings_bge FROM rag_embedding_worker;
REVOKE UPDATE, DELETE, TRUNCATE ON rag.chunk_embeddings_e5 FROM rag_embedding_worker;

-- Application Reader Permissions (rag_readonly / rag_developer_readonly)
GRANT SELECT ON rag.embedding_models TO rag_readonly;
GRANT SELECT ON rag.chunk_embeddings_384 TO rag_readonly;
GRANT SELECT ON rag.chunk_embeddings_minilm TO rag_readonly;
GRANT SELECT ON rag.chunk_embeddings_bge TO rag_readonly;
GRANT SELECT ON rag.chunk_embeddings_e5 TO rag_readonly;
