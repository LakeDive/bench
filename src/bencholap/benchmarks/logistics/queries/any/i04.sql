-- Metadata discovery over the whole catalog: columns per schema of every schema (all datasets of the catalog;
-- the result depends on which datasets are built, so compare it within a run only).
SELECT table_schema, count(DISTINCT table_name) AS tables, count(*) AS columns
FROM information_schema.columns
GROUP BY table_schema
ORDER BY table_schema
