-- DuckDB override of i02 (canonical: queries/any/i02.sql)
-- reason: refused, because information_schema of DuckDB lists the tables of its own database and not those of the Iceberg schema as the current ones; the result would be wrong without an error.
SELECT error('not supported: information_schema of DuckDB lists the tables of its own database and not those of the Iceberg schema as the current ones')
