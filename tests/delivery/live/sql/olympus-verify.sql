-- Run on production_olympus as an administrator with:
-- psql -X -v ON_ERROR_STOP=1 -At -F "$(printf '\t')" -f olympus-verify.sql
SELECT 'db_roles', count(*) = 3 AND coalesce(bool_and(
  rolconfig IS NOT NULL AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
  AND CASE rolname
    WHEN 'olympus_migrator' THEN rolconnlimit = 5
    WHEN 'olympus_app' THEN rolconnlimit = 20 AND NOT rolinherit
      -- PostgreSQL can store time GUCs as bare milliseconds or with units.
      AND rolconfig && ARRAY['statement_timeout=15s', 'statement_timeout=15000ms', 'statement_timeout=15000']
      AND rolconfig && ARRAY['lock_timeout=3s', 'lock_timeout=3000ms', 'lock_timeout=3000']
      AND rolconfig && ARRAY['idle_in_transaction_session_timeout=30s', 'idle_in_transaction_session_timeout=30000ms', 'idle_in_transaction_session_timeout=30000']
    WHEN 'olympus_backup' THEN rolconnlimit = 3 AND NOT rolinherit
    ELSE false END
  AND rolconfig @> ARRAY['search_path=olympus']), false)
FROM pg_roles WHERE rolname LIKE 'olympus\_%' ESCAPE '\';
SELECT 'db_schema_owner', coalesce((SELECT pg_get_userbyid(nspowner) = 'olympus_migrator'
  FROM pg_namespace WHERE nspname = 'olympus'), false);
SELECT 'db_no_memberships', NOT EXISTS (
 SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member
 WHERE r.rolname IN ('olympus_app', 'olympus_backup'));
