-- DuckDB override of i05 (canonical: queries/any/i05.sql)
-- reason: SQLGlot does not parse SHOW; the canonical text as it is lists the same tables in DuckDB.
-- Metadata discovery with SHOW: the tables of the schema.
SHOW TABLES
