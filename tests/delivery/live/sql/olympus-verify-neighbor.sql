-- Run once as an administrator on every other connectable database; aggregate all rows.
SELECT 'db_neighbors_unreadable', current_database(), r.rolname,
 count(c.oid) = 0
FROM pg_roles r
LEFT JOIN (pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  AND c.relkind IN ('r','v','m','p')
  AND n.nspname NOT IN ('pg_catalog','information_schema')
  AND n.nspname NOT LIKE 'pg_toast%'
  AND n.nspname NOT LIKE 'pg_temp_%')
 ON has_table_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE,DELETE')
WHERE r.rolname IN ('olympus_app','olympus_migrator','olympus_backup')
GROUP BY r.rolname ORDER BY r.rolname;
