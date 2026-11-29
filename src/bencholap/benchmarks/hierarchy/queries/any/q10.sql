-- Loyal customers: buyers in all three channels in 2001 (INTERSECT) who returned nothing in 2001 (EXCEPT), attributed
-- to the level-4 manager above their owner (top-down recursion) and to their geographic unit. Set operations over
-- DISTINCT sub-queries, then 19 joins to describe the survivors. 19 joins.
WITH RECURSIVE subtree(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 4
    UNION ALL
    SELECT st.mgr_id, e.e_emp_id, st.depth + 1
    FROM subtree st
    JOIN employee e ON e.e_manager_id = st.emp_id),
store_buyers(customer_sk) AS (
    SELECT DISTINCT ss.ss_customer_sk
    FROM store_sales ss
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    JOIN item i ON ss.ss_item_sk = i.i_item_sk
    WHERE d.d_year = 2001 AND i.i_current_price > 5 AND ss.ss_customer_sk IS NOT NULL),
catalog_buyers(customer_sk) AS (
    SELECT DISTINCT cs.cs_bill_customer_sk
    FROM catalog_sales cs
    JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
    JOIN item i ON cs.cs_item_sk = i.i_item_sk
    WHERE d.d_year = 2001 AND i.i_current_price > 5 AND cs.cs_bill_customer_sk IS NOT NULL),
web_buyers(customer_sk) AS (
    SELECT DISTINCT ws.ws_bill_customer_sk
    FROM web_sales ws
    JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
    JOIN item i ON ws.ws_item_sk = i.i_item_sk
    WHERE d.d_year = 2001 AND i.i_current_price > 5 AND ws.ws_bill_customer_sk IS NOT NULL),
returners(customer_sk) AS (
    SELECT DISTINCT sr.sr_customer_sk
    FROM store_returns sr
    JOIN date_dim d ON sr.sr_returned_date_sk = d.d_date_sk
    WHERE d.d_year = 2001 AND sr.sr_customer_sk IS NOT NULL),
loyal(customer_sk) AS (
    SELECT customer_sk FROM store_buyers
    INTERSECT
    SELECT customer_sk FROM catalog_buyers
    INTERSECT
    SELECT customer_sk FROM web_buyers
    EXCEPT
    SELECT customer_sk FROM returners)
SELECT mgr.e_name AS manager,
       gu.geo_kind,
       count(*) AS customers,
       count(DISTINCT cd.cd_education_status) AS education_levels,
       count(DISTINCT ca.ca_state) AS states,
       min(c.c_birth_year) AS oldest_birth_year,
       max(ib.ib_upper_bound) AS top_income_bound,
       sum(CASE WHEN co2.co_customer_sk IS NOT NULL THEN 1 ELSE 0 END) AS with_secondary_owner
FROM loyal l
JOIN customer c ON c.c_customer_sk = l.customer_sk
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN subtree st ON st.emp_id = co.co_emp_id
JOIN employee mgr ON mgr.e_emp_id = st.mgr_id
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
LEFT JOIN customer_owner co2 ON co2.co_customer_sk = c.c_customer_sk AND co2.co_role = 'secondary'
GROUP BY mgr.e_name, gu.geo_kind
ORDER BY customers DESC, manager, gu.geo_kind
LIMIT 100
