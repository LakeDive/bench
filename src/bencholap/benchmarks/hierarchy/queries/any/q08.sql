-- The question of q07 with explicit joins in the opposite order: the subtree and the owners first, the fact table
-- joined in the middle and the small dimensions last, and the one-row CTE as a CROSS JOIN. 16 joins.
WITH RECURSIVE subtree(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 5
    UNION ALL
    SELECT st.mgr_id, e.e_emp_id, st.depth + 1
    FROM subtree st
    JOIN employee e ON e.e_manager_id = st.emp_id),
mgr_sales(mgr_id, customers, lines, paid, profit) AS (
    SELECT st.mgr_id, count(DISTINCT c.c_customer_sk), count(*), sum(ss.ss_net_paid), sum(ss.ss_net_profit)
    FROM subtree st
    JOIN customer_owner co ON co.co_emp_id = st.emp_id AND co.co_role = 'primary'
    JOIN customer c ON c.c_customer_sk = co.co_customer_sk
    JOIN store_sales ss ON ss.ss_customer_sk = c.c_customer_sk
    JOIN date_dim d ON d.d_date_sk = ss.ss_sold_date_sk AND d.d_year = 2001
    JOIN item i ON i.i_item_sk = ss.ss_item_sk AND i.i_current_price > 20
    JOIN customer_address ca ON ca.ca_address_sk = c.c_current_addr_sk
    JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
    JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id AND gu.geo_level >= 3
    JOIN household_demographics hd ON hd.hd_demo_sk = c.c_current_hdemo_sk
    JOIN income_band ib ON ib.ib_income_band_sk = hd.hd_income_band_sk AND ib.ib_lower_bound >= 0
    JOIN customer_demographics cd ON cd.cd_demo_sk = c.c_current_cdemo_sk
    JOIN promotion p ON p.p_promo_sk = ss.ss_promo_sk
    JOIN store s ON s.s_store_sk = ss.ss_store_sk
    GROUP BY st.mgr_id),
global_avg(avg_paid, avg_customers) AS (
    SELECT avg(paid), avg(customers) FROM mgr_sales)
SELECT m.e_emp_id,
       m.e_name,
       ms.customers,
       ms.lines,
       ms.paid,
       ms.profit,
       round(ms.paid / ga.avg_paid, 4) AS paid_vs_average,
       round(CAST(ms.customers AS decimal(18, 4)) / ga.avg_customers, 4) AS customers_vs_average,
       rank() OVER (ORDER BY ms.paid DESC, m.e_emp_id) AS paid_rank
FROM mgr_sales ms
CROSS JOIN global_avg ga
JOIN employee m ON m.e_emp_id = ms.mgr_id
WHERE ms.paid > ga.avg_paid * 0.5
ORDER BY paid_rank
LIMIT 100
