-- Billing joined to payments on the invoice id, a masked column (hashed for the mask users), with the amounts
-- (masked to NULL) summed per currency and payment method. Shows whether masks stop dynamic filters and pushdown.
SELECT bi.currency,
       p.method,
       count(*) AS lines,
       count(DISTINCT bi.invoice_id) AS invoices,
       count(DISTINCT bi.customer_ref) AS customers,
       sum(bi.amount) AS billed,
       sum(p.amount) AS paid,
       sum(dm.amount) AS demurrage,
       sum(dt.amount) AS detention
FROM billing bi
JOIN payments p ON p.invoice_id = bi.invoice_id
JOIN shipments s ON s.container_id = bi.container_id
LEFT JOIN demurrage dm ON dm.container_id = bi.container_id
LEFT JOIN detention dt ON dt.container_id = bi.container_id
WHERE s.origin_port IN ('P001', 'P002', 'P003', 'P010', 'P020', 'P030')
GROUP BY bi.currency, p.method
ORDER BY bi.currency, p.method
