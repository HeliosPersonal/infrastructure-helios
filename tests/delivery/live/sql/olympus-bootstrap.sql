-- Supply migrator_pw, app_pw and backup_pw through psql standard input.
-- Run outside a transaction with psql -X -v ON_ERROR_STOP=1.
SELECT format('CREATE ROLE olympus_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 5 PASSWORD %L', :'migrator_pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'olympus_migrator') \gexec
SELECT format('CREATE ROLE olympus_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 20 PASSWORD %L', :'app_pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'olympus_app') \gexec
SELECT format('CREATE ROLE olympus_backup LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 3 PASSWORD %L', :'backup_pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'olympus_backup') \gexec
ALTER ROLE olympus_backup SET search_path = olympus;
ALTER ROLE olympus_migrator SET search_path = olympus;
ALTER ROLE olympus_app SET search_path = olympus;
ALTER ROLE olympus_app SET statement_timeout = '15s';
ALTER ROLE olympus_app SET lock_timeout = '3s';
ALTER ROLE olympus_app SET idle_in_transaction_session_timeout = '30s';
SELECT 'CREATE DATABASE production_olympus OWNER olympus_migrator'
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'production_olympus') \gexec
REVOKE ALL ON DATABASE production_olympus FROM PUBLIC;
GRANT CONNECT ON DATABASE production_olympus TO olympus_app, olympus_migrator, olympus_backup;
\connect production_olympus
CREATE SCHEMA IF NOT EXISTS olympus AUTHORIZATION olympus_migrator;
GRANT USAGE ON SCHEMA olympus TO olympus_app, olympus_backup;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
