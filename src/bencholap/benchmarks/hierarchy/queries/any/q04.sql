-- Store sales against store returns per geographic unit at depth 8 of the geography tree. The recursive
-- subtree is read by both sides of a FULL OUTER JOIN (so it is planned twice); COALESCE merges the sides.
-- 17 joins, the sales CTE and the returns CTE are bushy sub-plans joined at the end.
WITH RECURSIVE sub(top_id, geo_id, depth) AS (
    SELECT geo_id, geo_id, 0 FROM geo_unit WHERE geo_level = 8
    UNION ALL
    SELECT sb.top_id, g.geo_id, sb.depth + 1
    FROM sub sb
    JOIN geo_unit g ON g.geo_parent_id = sb.geo_id),
sales(top_id, sold_lines, sold_qty, sold_paid) AS (
    SELECT sb.top_id,
           count(*) AS sold_lines,
           sum(ss.ss_quantity) AS sold_qty,
           sum(ss.ss_net_paid) AS sold_paid
    FROM store_sales ss
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
    JOIN sub sb ON sb.geo_id = ag.ag_geo_id
    JOIN item i ON ss.ss_item_sk = i.i_item_sk
    WHERE d.d_year = 2000 AND i.i_current_price BETWEEN 10 AND 60
    GROUP BY sb.top_id),
returns(top_id, returned_lines, returned_qty, returned_amt) AS (
    SELECT sb.top_id,
           count(*) AS returned_lines,
           sum(sr.sr_return_quantity) AS returned_qty,
           sum(sr.sr_return_amt) AS returned_amt
    FROM store_returns sr
    JOIN date_dim d ON sr.sr_returned_date_sk = d.d_date_sk
    JOIN customer c ON sr.sr_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
    JOIN sub sb ON sb.geo_id = ag.ag_geo_id
    JOIN item i ON sr.sr_item_sk = i.i_item_sk
    WHERE d.d_year = 2000 AND i.i_current_price BETWEEN 10 AND 60
    GROUP BY sb.top_id)
SELECT COALESCE(s.top_id, r.top_id) AS geo_id,
       g.geo_name,
       g.geo_kind,
       COALESCE(s.sold_lines, 0) AS sold_lines,
       COALESCE(s.sold_paid, 0) AS sold_paid,
       COALESCE(r.returned_lines, 0) AS returned_lines,
       COALESCE(r.returned_amt, 0) AS returned_amt,
       CASE WHEN COALESCE(s.sold_paid, 0) = 0 THEN NULL
            ELSE round(COALESCE(r.returned_amt, 0) / s.sold_paid, 4) END AS return_ratio,
       rank() OVER (ORDER BY COALESCE(r.returned_amt, 0) DESC, COALESCE(s.top_id, r.top_id)) AS return_rank,
       COALESCE(ac.addresses, 0) AS addresses
FROM sales s
FULL OUTER JOIN returns r ON s.top_id = r.top_id
JOIN geo_unit g ON g.geo_id = COALESCE(s.top_id, r.top_id)
LEFT JOIN geo_unit pg ON pg.geo_id = g.geo_parent_id
LEFT JOIN (SELECT ag_geo_id, count(*) AS addresses FROM address_geo GROUP BY ag_geo_id) ac ON ac.ag_geo_id = g.geo_id
ORDER BY return_rank, geo_id
LIMIT 100
