-- Run as olympus_app on production_olympus with psql -X -v ON_ERROR_STOP=1 -At.
-- Savepoints undo successful attempts too. Only SQLSTATE 42501 is a pass.
BEGIN;
SAVEPOINT olympus_probe;
\set ON_ERROR_STOP off
CREATE TABLE olympus.t12_ddl_probe(x int);
\set olympus_state :SQLSTATE
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT olympus_probe;
SAVEPOINT public_probe;
\set ON_ERROR_STOP off
CREATE TABLE public.t12_ddl_probe(x int);
\set public_state :SQLSTATE
\set ON_ERROR_STOP on
ROLLBACK TO SAVEPOINT public_probe;
SELECT 'db_app_ddl_denied', current_user = 'olympus_app'
 AND current_database() = 'production_olympus'
 AND :'olympus_state' = '42501' AND :'public_state' = '42501';
ROLLBACK;
