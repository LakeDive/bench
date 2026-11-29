-- All 1,000 columns of a few rows: Trino checks and asks for a mask of every column.
SELECT *
FROM wide_events
WHERE container_id >= 'CNT0100000'
ORDER BY container_id
LIMIT 5
