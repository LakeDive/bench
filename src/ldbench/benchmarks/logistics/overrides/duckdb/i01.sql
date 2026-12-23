-- DuckDB override of i01 (canonical: queries/any/i01.sql)
-- reason: refused, because information_schema of DuckDB counts the schemas of all its databases, not only those of the Iceberg catalog; the result would be wrong without an error.
SELECT error('not supported: information_schema of DuckDB counts the schemas of all its databases, not only those of the Iceberg catalog')
