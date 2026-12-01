-- ==============================================================================
-- Migration: 000_provision_roles.sql
-- Description: Provision dedicated least-privilege owner and worker roles for versioned RAG embeddings.
-- Target Database: company_rag
-- Schema: rag
-- Execution Identity: DBA (rag_admin or superuser)
-- Idempotency: Fully idempotent; checks role existence and enforces exact attributes.
-- Security Safeguard: Does NOT modify, revoke, or alter any existing rag_ingest or rag_ingest_role memberships.
-- ==============================================================================

DO $$
BEGIN
    -- --------------------------------------------------------------------------
    -- 1. Create Dedicated NOLOGIN Owner Role for new embedding objects
    -- --------------------------------------------------------------------------
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rag_embedding_owner') THEN
        CREATE ROLE rag_embedding_owner 
            NOLOGIN 
            NOSUPERUSER 
            NOCREATEDB 
            NOCREATEROLE 
            NOREPLICATION 
            NOBYPASSRLS;
        RAISE NOTICE 'Role rag_embedding_owner created successfully.';
    ELSE
        ALTER ROLE rag_embedding_owner 
            NOLOGIN 
            NOSUPERUSER 
            NOCREATEDB 
            NOCREATEROLE 
            NOREPLICATION 
            NOBYPASSRLS;
        RAISE NOTICE 'Role rag_embedding_owner attributes reconciled.';
    END IF;

    -- Grant Schema Privileges to Owner
    GRANT USAGE, CREATE ON SCHEMA rag TO rag_embedding_owner;

    -- --------------------------------------------------------------------------
    -- 2. Create Dedicated LOGIN Worker Role for Embedding Generation
    -- --------------------------------------------------------------------------
    -- NOTE: Password is NOT stored in Git. Configured by DBA at provisioning time.
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rag_embedding_worker') THEN
        CREATE ROLE rag_embedding_worker 
            LOGIN 
            NOINHERIT 
            NOSUPERUSER 
            NOCREATEDB 
            NOCREATEROLE 
            NOREPLICATION 
            NOBYPASSRLS 
            PASSWORD '<SECURE_WORKER_PASSWORD_CONFIGURED_BY_DBA>';
        RAISE NOTICE 'Role rag_embedding_worker created successfully.';
    ELSE
        ALTER ROLE rag_embedding_worker 
            NOINHERIT 
            NOSUPERUSER 
            NOCREATEDB 
            NOCREATEROLE 
            NOREPLICATION 
            NOBYPASSRLS;
        RAISE NOTICE 'Role rag_embedding_worker attributes reconciled.';
    END IF;

    -- --------------------------------------------------------------------------
    -- 3. Configure Strict Least-Privilege Grants for Worker
    -- --------------------------------------------------------------------------
    GRANT USAGE ON SCHEMA rag TO rag_embedding_worker;

    -- Worker can strictly SELECT source records and text chunks (READ-ONLY)
    GRANT SELECT ON rag.text_chunks TO rag_embedding_worker;
    GRANT SELECT ON rag.source_records TO rag_embedding_worker;

    -- Explicit Safeguard: Worker has zero write privileges on corpus tables
    REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON rag.text_chunks FROM rag_embedding_worker;
    REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON rag.source_records FROM rag_embedding_worker;

    -- Existing ingestion roles (rag_ingest, rag_ingest_role) are left completely untouched.
END $$;
