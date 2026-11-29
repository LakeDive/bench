-- One operational table: shipments per origin port and status (with access control: the row filter
-- of the user on one scan).
SELECT origin_port,
       status,
       count(*) AS shipments,
       count(DISTINCT destination_port) AS destinations,
       min(event_ts) AS first_event,
       max(event_ts) AS last_event
FROM shipments
WHERE event_ts >= TIMESTAMP '2022-01-01 00:00:00'
GROUP BY origin_port, status
ORDER BY origin_port, status
