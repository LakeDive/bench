-- Metadata discovery: the schemas of the catalog (every check of a schema goes to the access control).
SELECT count(*) AS schemas FROM information_schema.schemata
