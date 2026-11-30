-- Shipments with bookings, billing, payments and customs per origin port (5 tables, 4 LEFT JOINs on container_id). With access control
-- every table gets the user's row filter: 5 filters, with EXISTS / IN 5 semi joins on access_manifest.
SELECT s.origin_port,
       count(*) AS shipments,
       count(b.status) AS bookings_rows,
       count(DISTINCT b.customer_ref) AS bookings_customer_refs,
       count(bx.status) AS billing_rows,
       count(DISTINCT bx.invoice_id) AS billing_invoice_ids,
       sum(bx.amount) AS billing_amount,
       count(DISTINCT bx.customer_ref) AS billing_customer_refs,
       count(p.status) AS payments_rows,
       count(DISTINCT p.invoice_id) AS payments_invoice_ids,
       sum(p.amount) AS payments_amount,
       count(c.status) AS customs_rows,
       sum(c.duty_amount) AS customs_duty_amount
FROM shipments s
LEFT JOIN bookings b ON b.container_id = s.container_id
LEFT JOIN billing bx ON bx.container_id = s.container_id
LEFT JOIN payments p ON p.container_id = s.container_id
LEFT JOIN customs c ON c.container_id = s.container_id
WHERE s.event_ts >= TIMESTAMP '2021-01-01 00:00:00'
GROUP BY s.origin_port
ORDER BY s.origin_port
