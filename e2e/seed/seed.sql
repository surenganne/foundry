-- E2E seed (synthetic data only). Backend-agnostic: loadable into the legacy Prisma schema and,
-- later, the Alembic-managed FastAPI schema. Run with psql and these variables (generated per run):
--   -v admin_hash=<bcrypt>  -v apikey_hash=<sha256 hex>  -v apikey_prefix=<first chars of key>
-- Fixed UUIDs/timestamps so golden recordings are stable. Resets ALL data first.
\set ON_ERROR_STOP on

DO $$
DECLARE t text;
BEGIN
  SELECT string_agg(format('%I', tablename), ', ') INTO t
  FROM pg_tables WHERE schemaname = 'public' AND tablename NOT IN ('_prisma_migrations', 'alembic_version');
  IF t IS NOT NULL THEN EXECUTE 'TRUNCATE ' || t || ' RESTART IDENTITY CASCADE'; END IF;
END $$;

-- Tenant A (the one the e2e client authenticates as) and tenant B (cross-tenant isolation probes)
INSERT INTO "Company" (uuid, name, "emailDomains", "localAuthEnabled", "oidcEnabled", "createdAt", "updatedAt") VALUES
 ('00000000-0000-4000-8000-000000000001', 'Acme Test Co',   '{example.test}', true, false, '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'),
 ('00000000-0000-4000-8000-000000000002', 'Globex Test Co', '{globex.test}',  true, false, '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');

INSERT INTO "User" (uuid, "companyUuid", "oidcSub", email, name, "authType", username, "localEmail", "passwordHash", status, "workspaceAdmin", "createdAt") VALUES
 ('00000000-0000-4000-8000-000000000011', '00000000-0000-4000-8000-000000000001', 'local_00000000-0000-4000-8000-000000000011',
  'admin@example.test', 'E2E Admin', 'local', 'e2e-admin', 'admin@example.test', :'admin_hash', 'active', true, '2025-01-01T00:00:00Z'),
 ('00000000-0000-4000-8000-000000000012', '00000000-0000-4000-8000-000000000002', 'local_00000000-0000-4000-8000-000000000012',
  'admin@globex.test', 'Globex Admin', 'local', 'globex-admin', 'admin@globex.test', NULL, 'active', true, '2025-01-01T00:00:00Z');

INSERT INTO "Agent" (uuid, "companyUuid", name, roles, permissions, "ownerUuid", "createdAt") VALUES
 ('00000000-0000-4000-8000-000000000021', '00000000-0000-4000-8000-000000000001', 'e2e-pm-agent', '{pm_agent}', '{}',
  '00000000-0000-4000-8000-000000000011', '2025-01-01T00:00:00Z');

INSERT INTO "ApiKey" (uuid, "companyUuid", "agentUuid", "keyHash", "keyPrefix", name, "createdAt") VALUES
 ('00000000-0000-4000-8000-000000000031', '00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000021',
  :'apikey_hash', :'apikey_prefix', 'e2e key', '2025-01-01T00:00:00Z');

INSERT INTO "Project" (uuid, "companyUuid", name, description, visibility, "createdByUuid", "createdAt", "updatedAt") VALUES
 ('00000000-0000-4000-8000-000000000041', '00000000-0000-4000-8000-000000000001', 'Alpha Project', 'Seed project A1', 'public',
  '00000000-0000-4000-8000-000000000011', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'),
 ('00000000-0000-4000-8000-000000000042', '00000000-0000-4000-8000-000000000002', 'Globex Project', 'Seed project B1', 'public',
  '00000000-0000-4000-8000-000000000012', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');

INSERT INTO "Idea" (uuid, "companyUuid", "projectUuid", title, content, status, "createdByUuid", "createdAt", "updatedAt") VALUES
 ('00000000-0000-4000-8000-000000000051', '00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000041',
  'Seed idea A1', 'Synthetic idea content', 'open', '00000000-0000-4000-8000-000000000011', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'),
 ('00000000-0000-4000-8000-000000000052', '00000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000042',
  'Seed idea B1', 'Synthetic idea content', 'open', '00000000-0000-4000-8000-000000000012', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');

INSERT INTO "Task" (uuid, "companyUuid", "projectUuid", title, description, status, priority, "createdByUuid", "createdAt", "updatedAt") VALUES
 ('00000000-0000-4000-8000-000000000061', '00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000041',
  'Seed task A1', 'Synthetic task', 'open', 'medium', '00000000-0000-4000-8000-000000000011', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z'),
 ('00000000-0000-4000-8000-000000000062', '00000000-0000-4000-8000-000000000002', '00000000-0000-4000-8000-000000000042',
  'Seed task B1', 'Synthetic task', 'open', 'medium', '00000000-0000-4000-8000-000000000012', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
