-- Enable ParadeDB extensions in PostgreSQL 17
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Create restricted read-only role for erp_ledger_mcp (OWASP ASI least-privilege)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'erp_readonly') THEN
        CREATE ROLE erp_readonly WITH LOGIN PASSWORD 'erp_readonly_pass';
    END IF;
END
$$;

GRANT CONNECT ON DATABASE reconledger TO erp_readonly;
GRANT USAGE ON SCHEMA public TO erp_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO erp_readonly;
