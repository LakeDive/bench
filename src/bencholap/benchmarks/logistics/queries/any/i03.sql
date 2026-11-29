-- Metadata discovery: the columns of every table of the schema (about 22,000 columns in 1,032 tables).
SELECT table_name, count(*) AS columns, count_if(data_type = 'double') AS double_columns
FROM information_schema.columns
WHERE table_schema = current_schema
GROUP BY table_name
ORDER BY table_name
