-- Customer growth over four years: one CTE (spend per customer and year) is read four times and self-joined,
-- then the customers are attributed to the level-6 manager above their owner (top-down recursion) and described
-- with 8 more joins. 18 joins; sums of differences, FILTER and COALESCE.
WITH RECURSIVE subtree(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 6
    UNION ALL
    SELECT st.mgr_id, e.e_emp_id, st.depth + 1
    FROM subtree st
    JOIN employee e ON e.e_manager_id = st.emp_id),
cust_year(customer_sk, yr, paid, lines) AS (
    SELECT ss.ss_customer_sk, d.d_year, sum(ss.ss_net_paid), count(*)
    FROM store_sales ss
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    JOIN item i ON ss.ss_item_sk = i.i_item_sk
    JOIN store s ON ss.ss_store_sk = s.s_store_sk
    JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
    WHERE d.d_year BETWEEN 1999 AND 2002 AND ss.ss_customer_sk IS NOT NULL
    GROUP BY ss.ss_customer_sk, d.d_year)
SELECT mgr.e_emp_id AS manager_id,
       mgr.e_name AS manager,
       count(*) AS customers,
       sum(y2000.paid - y1999.paid) AS growth_2000,
       sum(y2001.paid - y2000.paid) AS growth_2001,
       sum(COALESCE(y2002.paid, 0) - y2001.paid) AS growth_2002,
       count(*) FILTER (WHERE y2002.customer_sk IS NULL) AS lost_in_2002,
       count(*) FILTER (WHERE y2001.paid > 2 * y1999.paid) AS doubled,
       count(DISTINCT ca.ca_state) AS states,
       count(DISTINCT gu.geo_id) AS geo_units,
       max(ib.ib_upper_bound) AS top_income_bound
FROM cust_year y1999
JOIN cust_year y2000 ON y2000.customer_sk = y1999.customer_sk AND y2000.yr = 2000
JOIN cust_year y2001 ON y2001.customer_sk = y1999.customer_sk AND y2001.yr = 2001
LEFT JOIN cust_year y2002 ON y2002.customer_sk = y1999.customer_sk AND y2002.yr = 2002
JOIN customer c ON c.c_customer_sk = y1999.customer_sk
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN subtree st ON st.emp_id = co.co_emp_id
JOIN employee mgr ON mgr.e_emp_id = st.mgr_id
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
WHERE y1999.yr = 1999
GROUP BY mgr.e_emp_id, mgr.e_name
ORDER BY customers DESC, manager_id
LIMIT 100
