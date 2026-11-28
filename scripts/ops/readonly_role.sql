-- Read-only Neon role for everything that only reads: Metabase, the agent,
-- the MCP server and the demo. The write role is used only by ingestion.
--
-- Idempotent: safe to run again after new schemas or tables appear.
-- Run it as the role that owns the tables (the ingestion / dbt role), so the
-- ALTER DEFAULT PRIVILEGES below cover the tables that role creates later.
--
-- Schemas granted: public (dbt marts), public_staging (dbt staging views),
-- pea_raw (dlt raw tables). Any other schema, including a future private
-- one, gets nothing unless it is added here on purpose.
--
-- No password is set here: the author sets it, see scripts/ops/README.md.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pulse_readonly') THEN
        CREATE ROLE pulse_readonly NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

-- Connect, but create nothing in the database.
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO pulse_readonly', current_database());
    EXECUTE format('REVOKE CREATE, TEMPORARY ON DATABASE %I FROM pulse_readonly', current_database());
END
$$;

-- Schemas may not exist yet on a fresh database; create them empty so the
-- grants below never fail.
CREATE SCHEMA IF NOT EXISTS public_staging;
CREATE SCHEMA IF NOT EXISTS pea_raw;

REVOKE CREATE ON SCHEMA public FROM pulse_readonly;

GRANT USAGE ON SCHEMA public, public_staging, pea_raw TO pulse_readonly;

GRANT SELECT ON ALL TABLES IN SCHEMA public, public_staging, pea_raw TO pulse_readonly;

ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO pulse_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public_staging GRANT SELECT ON TABLES TO pulse_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA pea_raw GRANT SELECT ON TABLES TO pulse_readonly;
