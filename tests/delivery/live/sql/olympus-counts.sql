-- Run via psql -X -v ON_ERROR_STOP=1 -Atq -F <tab> as the owner of the source or scratch schema.
SELECT format('SELECT %L, count(*) FROM olympus.%I', tablename, tablename)
FROM pg_tables WHERE schemaname = 'olympus' ORDER BY tablename \gexec
