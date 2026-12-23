-- DuckDB override of i04 (canonical: queries/any/i04.sql)
-- reason: refused, because information_schema of DuckDB does not know the columns of an Iceberg table before the table is used, and returns placeholders; the result would be wrong without an error.
SELECT error('not supported: information_schema of DuckDB does not know the columns of an Iceberg table before the table is used, and returns placeholders')
