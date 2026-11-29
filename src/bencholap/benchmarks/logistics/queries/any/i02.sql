-- Metadata discovery: every table of the schema (32 tables and 1,000 empty ones).
SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = current_schema ORDER BY table_name
