-- All 30 operational tables per origin port; the three event tables are aggregated per container first (30 tables, 29 LEFT JOINs on container_id). With access control
-- every table gets the user's row filter: 30 filters, with EXISTS / IN 30 semi joins on access_manifest.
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
       count(td.status) AS truck_dispatches_rows,
       count(sc.status) AS seal_checks_rows,
       count(d.status) AS documents_rows,
       count(hd.status) AS hazmat_declarations_rows,
       count(dr.status) AS damage_reports_rows,
       sum(dr.amount) AS damage_reports_amount,
       count(dx.status) AS demurrage_rows,
       sum(dx.amount) AS demurrage_amount,
       count(dxx.status) AS detention_rows,
       sum(dxx.amount) AS detention_amount,
       count(er.status) AS empty_returns_rows,
       count(m.status) AS maintenance_rows,
       sum(m.amount) AS maintenance_amount,
       count(do.status) AS delivery_orders_rows,
       count(DISTINCT do.customer_ref) AS delivery_orders_customer_refs,
       count(ch.status) AS carrier_handoffs_rows,
       count(fs.status) AS fuel_surcharges_rows,
       sum(fs.amount) AS fuel_surcharges_amount,
       sum(fs.rate) AS fuel_surcharges_rate,
       count(cf.status) AS customer_feedback_rows,
       count(DISTINCT cf.customer_ref) AS customer_feedback_customer_refs,
       sum(te.events) AS tracking_events_rows,
       sum(tr.events) AS temperature_readings_rows,
       sum(gm.events) AS gate_moves_rows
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
LEFT JOIN seal_checks sc ON sc.container_id = s.container_id
LEFT JOIN documents d ON d.container_id = s.container_id
LEFT JOIN hazmat_declarations hd ON hd.container_id = s.container_id
LEFT JOIN damage_reports dr ON dr.container_id = s.container_id
LEFT JOIN demurrage dx ON dx.container_id = s.container_id
LEFT JOIN detention dxx ON dxx.container_id = s.container_id
LEFT JOIN empty_returns er ON er.container_id = s.container_id
LEFT JOIN maintenance m ON m.container_id = s.container_id
LEFT JOIN delivery_orders do ON do.container_id = s.container_id
LEFT JOIN carrier_handoffs ch ON ch.container_id = s.container_id
LEFT JOIN fuel_surcharges fs ON fs.container_id = s.container_id
LEFT JOIN customer_feedback cf ON cf.container_id = s.container_id
LEFT JOIN (SELECT container_id, count(*) AS events FROM tracking_events GROUP BY container_id) te
    ON te.container_id = s.container_id
LEFT JOIN (SELECT container_id, count(*) AS events FROM temperature_readings GROUP BY container_id) tr
    ON tr.container_id = s.container_id
LEFT JOIN (SELECT container_id, count(*) AS events FROM gate_moves GROUP BY container_id) gm
    ON gm.container_id = s.container_id
WHERE s.event_ts >= TIMESTAMP '2021-01-01 00:00:00'
GROUP BY s.origin_port
ORDER BY s.origin_port
