-- Window functions over the employee tree: a top-down recursion builds every employee's path, the owners' store sales
-- are summed per employee, and then ranked among siblings (same manager) and among all employees of the same depth,
-- with running totals along the siblings, LAG / LEAD, NTILE, PERCENT_RANK and FIRST_VALUE. 16 joins.
WITH RECURSIVE org(emp_id, depth, path) AS (
    SELECT e_emp_id, 0, CAST(e_emp_id AS varchar) FROM employee WHERE e_manager_id IS NULL
    UNION ALL
    SELECT e.e_emp_id, o.depth + 1, o.path || '/' || CAST(e.e_emp_id AS varchar)
    FROM org o
    JOIN employee e ON e.e_manager_id = o.emp_id),
emp_sales(emp_id, customers, paid, profit) AS (
    SELECT co.co_emp_id, count(DISTINCT c.c_customer_sk), sum(ss.ss_net_paid), sum(ss.ss_net_profit)
    FROM store_sales ss
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
    JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
    JOIN item i ON ss.ss_item_sk = i.i_item_sk
    JOIN store s ON ss.ss_store_sk = s.s_store_sk
    JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
    JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
    JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
    WHERE d.d_year = 2001
    GROUP BY co.co_emp_id),
ranked(e_emp_id, e_manager_id, depth, path_length, customers, paid, profit, sibling_rank, sibling_running_paid,
       previous_sibling_paid, next_sibling_paid, depth_quartile, depth_percent_rank, best_sibling) AS (
    SELECT e.e_emp_id, e.e_manager_id, o.depth, length(o.path) AS path_length, es.customers, es.paid, es.profit,
           rank() OVER (PARTITION BY e.e_manager_id ORDER BY es.paid DESC, e.e_emp_id) AS sibling_rank,
           sum(es.paid) OVER (PARTITION BY e.e_manager_id ORDER BY es.paid DESC, e.e_emp_id) AS sibling_running_paid,
           lag(es.paid) OVER (PARTITION BY e.e_manager_id ORDER BY es.paid DESC, e.e_emp_id) AS previous_sibling_paid,
           lead(es.paid) OVER (PARTITION BY e.e_manager_id ORDER BY es.paid DESC, e.e_emp_id) AS next_sibling_paid,
           ntile(4) OVER (PARTITION BY o.depth ORDER BY es.paid DESC, e.e_emp_id) AS depth_quartile,
           percent_rank() OVER (PARTITION BY o.depth ORDER BY es.paid, e.e_emp_id) AS depth_percent_rank,
           first_value(e.e_emp_id) OVER (PARTITION BY e.e_manager_id ORDER BY es.paid DESC, e.e_emp_id) AS best_sibling
    FROM org o
    JOIN employee e ON e.e_emp_id = o.emp_id
    JOIN emp_sales es ON es.emp_id = e.e_emp_id)
SELECT r.e_emp_id,
       e.e_name,
       r.depth,
       r.customers,
       r.paid,
       r.sibling_rank,
       r.sibling_running_paid,
       COALESCE(r.previous_sibling_paid, 0) AS previous_sibling_paid,
       COALESCE(r.next_sibling_paid, 0) AS next_sibling_paid,
       r.depth_quartile,
       round(r.depth_percent_rank, 4) AS depth_percent_rank,
       best.e_name AS best_sibling,
       mgr.e_name AS manager
FROM ranked r
JOIN employee e ON e.e_emp_id = r.e_emp_id
JOIN employee best ON best.e_emp_id = r.best_sibling
LEFT JOIN employee mgr ON mgr.e_emp_id = r.e_manager_id
WHERE r.sibling_rank <= 3 AND r.depth BETWEEN 10 AND 20
ORDER BY r.depth, r.sibling_rank, r.paid DESC, r.e_emp_id
LIMIT 200
