-- Store sales matched to their returns on the composite key (ticket number, item) and attributed to the level-3
-- division of the sale's owner (top-down recursion) and to the category and geographic kind. GROUPING SETS give
-- the totals per division, per category kind, per geo kind and overall in one pass. 17 joins.
WITH RECURSIVE division(div_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 3
    UNION ALL
    SELECT dv.div_id, e.e_emp_id, dv.depth + 1
    FROM division dv
    JOIN employee e ON e.e_manager_id = dv.emp_id)
SELECT dvs.e_name AS division,
       cat.cat_kind,
       gu.geo_kind,
       count(*) AS sold_lines,
       count(sr.sr_ticket_number) AS returned_lines,
       sum(ss.ss_net_paid) AS paid,
       sum(COALESCE(sr.sr_return_amt, 0)) AS returned,
       sum(COALESCE(sr.sr_fee, 0)) AS fees,
       grouping(dvs.e_name, cat.cat_kind, gu.geo_kind) AS grouping_id
FROM store_sales ss
LEFT JOIN store_returns sr ON ss.ss_ticket_number = sr.sr_ticket_number AND ss.ss_item_sk = sr.sr_item_sk
JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
LEFT JOIN date_dim rd ON sr.sr_returned_date_sk = rd.d_date_sk
JOIN item i ON ss.ss_item_sk = i.i_item_sk
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN category cat ON cat.cat_id = ic.ic_cat_id
JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN division dv ON dv.emp_id = co.co_emp_id
JOIN employee dvs ON dvs.e_emp_id = dv.div_id
JOIN store s ON ss.ss_store_sk = s.s_store_sk
JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
WHERE d.d_year = 2000 AND d.d_qoy = 4 AND cd.cd_gender = 'F'
GROUP BY GROUPING SETS ((dvs.e_name), (cat.cat_kind), (gu.geo_kind), (dvs.e_name, cat.cat_kind), ())
ORDER BY grouping_id, division NULLS FIRST, cat.cat_kind NULLS FIRST, gu.geo_kind NULLS FIRST
LIMIT 300
