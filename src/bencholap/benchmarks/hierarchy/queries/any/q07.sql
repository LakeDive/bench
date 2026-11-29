-- Sales of the subtrees below the level-5 managers against the average subtree, joined the old way: tables in a
-- comma separated FROM list (dimensions first, fact table last) with the join conditions in WHERE, and a CROSS JOIN
-- with a one-row CTE. q08 asks the same question with explicit joins in another order. 16 joins.
WITH RECURSIVE subtree(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 5
    UNION ALL
    SELECT st.mgr_id, e.e_emp_id, st.depth + 1
    FROM subtree st
    JOIN employee e ON e.e_manager_id = st.emp_id),
mgr_sales(mgr_id, customers, lines, paid, profit) AS (
    SELECT st.mgr_id, count(DISTINCT c.c_customer_sk), count(*), sum(ss.ss_net_paid), sum(ss.ss_net_profit)
    FROM income_band ib, household_demographics hd, customer_demographics cd, customer_address ca, geo_unit gu,
         address_geo ag, date_dim d, item i, promotion p, store s, customer c, customer_owner co, subtree st,
         store_sales ss
    WHERE ib.ib_income_band_sk = hd.hd_income_band_sk
      AND hd.hd_demo_sk = c.c_current_hdemo_sk
      AND cd.cd_demo_sk = c.c_current_cdemo_sk
      AND ca.ca_address_sk = c.c_current_addr_sk
      AND ag.ag_address_sk = ca.ca_address_sk
      AND gu.geo_id = ag.ag_geo_id
      AND co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
      AND st.emp_id = co.co_emp_id
      AND ss.ss_customer_sk = c.c_customer_sk
      AND ss.ss_sold_date_sk = d.d_date_sk
      AND ss.ss_item_sk = i.i_item_sk
      AND ss.ss_promo_sk = p.p_promo_sk
      AND ss.ss_store_sk = s.s_store_sk
      AND d.d_year = 2001 AND i.i_current_price > 20 AND gu.geo_level >= 3 AND ib.ib_lower_bound >= 0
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
FROM mgr_sales ms, global_avg ga, employee m
WHERE m.e_emp_id = ms.mgr_id
  AND ms.paid > ga.avg_paid * 0.5
ORDER BY paid_rank
LIMIT 100
