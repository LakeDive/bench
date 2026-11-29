-- Shipments with 14 more operational tables per origin port (15 tables, 14 LEFT JOINs on container_id). With access control
-- every table gets the user's row filter: 15 filters, with EXISTS / IN 15 semi joins on access_manifest.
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
       sum(c.duty_amount) AS customs_duty_amount,
       count(i.status) AS inspections_rows,
       count(ix.status) AS incidents_rows,
       count(ic.status) AS insurance_claims_rows,
       sum(ic.amount) AS insurance_claims_amount,
       count(wl.status) AS warehouse_logs_rows,
       count(yp.status) AS yard_positions_rows,
       count(cm.status) AS crane_moves_rows,
       count(pc.status) AS port_calls_rows,
       count(va.status) AS vessel_assignments_rows,
       count(rt.status) AS rail_transfers_rows,
       count(td.status) AS truck_dispatches_rows
FROM shipments s
LEFT JOIN bookings b ON b.container_id = s.container_id
LEFT JOIN billing bx ON bx.container_id = s.container_id
LEFT JOIN payments p ON p.container_id = s.container_id
LEFT JOIN customs c ON c.container_id = s.container_id
LEFT JOIN inspections i ON i.container_id = s.container_id
LEFT JOIN incidents ix ON ix.container_id = s.container_id
LEFT JOIN insurance_claims ic ON ic.container_id = s.container_id
LEFT JOIN warehouse_logs wl ON wl.container_id = s.container_id
LEFT JOIN yard_positions yp ON yp.container_id = s.container_id
LEFT JOIN crane_moves cm ON cm.container_id = s.container_id
LEFT JOIN port_calls pc ON pc.container_id = s.container_id
LEFT JOIN vessel_assignments va ON va.container_id = s.container_id
LEFT JOIN rail_transfers rt ON rt.container_id = s.container_id
LEFT JOIN truck_dispatches td ON td.container_id = s.container_id
WHERE s.event_ts >= TIMESTAMP '2021-01-01 00:00:00'
GROUP BY s.origin_port
ORDER BY s.origin_port
