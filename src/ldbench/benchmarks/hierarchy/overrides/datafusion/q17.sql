-- DataFusion override of q17 (canonical: queries/any/q17.sql)
-- reason: DataFusion does not UNNEST an array of a row it joins (a lateral join), but does in a SELECT list. So the paths are exploded there, in a common table expression of their own, and the query joins that instead. The path has a name in its first SELECT, because DataFusion wants different names there.
-- Management accounting: every catalog sale counts for all managers on the path from the CEO to the owner's employee.
-- A top-down recursion builds the path of every employee, UNNEST explodes it, and the managers on the 6 levels
-- 8 to 13 are ranked per level. 16 joins.
WITH RECURSIVE org(emp_id, depth, path) AS (
    SELECT e_emp_id, 0, CAST(e_emp_id AS varchar) AS path FROM employee WHERE e_manager_id IS NULL
    UNION ALL
    SELECT e.e_emp_id, o.depth + 1, o.path || '/' || CAST(e.e_emp_id AS varchar)
    FROM org o
    JOIN employee e ON e.e_manager_id = o.emp_id),
steps AS (
    SELECT emp_id, unnest(string_to_array(path, '/')) AS mgr_id FROM org),
managed(mgr_id, level, lines, customers, paid, profit) AS (
    SELECT mgr.e_emp_id, mgr.e_level, count(*), count(DISTINCT c.c_customer_sk), sum(cs.cs_net_paid),
           sum(cs.cs_net_profit)
    FROM catalog_sales cs
    JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
    JOIN item i ON cs.cs_item_sk = i.i_item_sk
    JOIN customer c ON cs.cs_bill_customer_sk = c.c_customer_sk
    JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
    JOIN steps u ON u.emp_id = co.co_emp_id
    JOIN employee mgr ON mgr.e_emp_id = CAST(u.mgr_id AS integer)
    JOIN customer_address ca ON cs.cs_bill_addr_sk = ca.ca_address_sk
    JOIN customer_demographics cd ON cs.cs_bill_cdemo_sk = cd.cd_demo_sk
    JOIN household_demographics hd ON cs.cs_bill_hdemo_sk = hd.hd_demo_sk
    JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
    JOIN warehouse w ON cs.cs_warehouse_sk = w.w_warehouse_sk
    JOIN promotion p ON cs.cs_promo_sk = p.p_promo_sk
    WHERE d.d_year = 2002 AND d.d_qoy = 1 AND mgr.e_level BETWEEN 8 AND 13
    GROUP BY mgr.e_emp_id, mgr.e_level)
SELECT m.level,
       e.e_emp_id,
       e.e_name,
       e.e_title,
       m.lines,
       m.customers,
       m.paid,
       m.profit,
       rank() OVER (PARTITION BY m.level ORDER BY m.paid DESC, e.e_emp_id) AS level_rank,
       round(m.paid / sum(m.paid) OVER (PARTITION BY m.level), 4) AS level_share,
       boss.e_name AS boss
FROM managed m
JOIN employee e ON e.e_emp_id = m.mgr_id
LEFT JOIN employee boss ON boss.e_emp_id = e.e_manager_id
WHERE e.e_status <> 'contractor'
ORDER BY m.level, level_rank, e.e_emp_id
LIMIT 150
