-- Sibling teams: the teams below level-12 managers (top-down recursion, read once) are ranked among the teams of the
-- same parent by size and by catalog sales (windows), and the siblings are paired with a non-equi self join of the
-- employee table. 16 joins.
WITH RECURSIVE team(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 12
    UNION ALL
    SELECT t.mgr_id, e.e_emp_id, t.depth + 1
    FROM team t
    JOIN employee e ON e.e_manager_id = t.emp_id),
team_stats(mgr_id, members, deepest, customers, lines, paid) AS (
    SELECT t.mgr_id, count(DISTINCT t.emp_id), max(t.depth), count(DISTINCT c.c_customer_sk), count(cs.cs_item_sk),
           COALESCE(sum(cs.cs_net_paid), 0)
    FROM team t
    LEFT JOIN customer_owner co ON co.co_emp_id = t.emp_id
    LEFT JOIN customer c ON c.c_customer_sk = co.co_customer_sk
    LEFT JOIN catalog_sales cs ON cs.cs_bill_customer_sk = c.c_customer_sk
        AND cs.cs_sold_date_sk IN (SELECT d_date_sk FROM date_dim WHERE d_year = 2001)
    LEFT JOIN item i ON cs.cs_item_sk = i.i_item_sk
    LEFT JOIN customer_address ca ON cs.cs_bill_addr_sk = ca.ca_address_sk
    LEFT JOIN warehouse w ON cs.cs_warehouse_sk = w.w_warehouse_sk
    LEFT JOIN promotion p ON cs.cs_promo_sk = p.p_promo_sk
    LEFT JOIN customer_demographics cd ON cs.cs_bill_cdemo_sk = cd.cd_demo_sk
    LEFT JOIN household_demographics hd ON cs.cs_bill_hdemo_sk = hd.hd_demo_sk
    LEFT JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
    GROUP BY t.mgr_id),
ranked(parent_id, mgr_id, members, deepest, paid, size_rank, paid_rank, gap) AS (
    SELECT m.e_manager_id, ts.mgr_id, ts.members, ts.deepest, ts.paid,
           rank() OVER (PARTITION BY m.e_manager_id ORDER BY ts.members DESC, ts.mgr_id),
           rank() OVER (PARTITION BY m.e_manager_id ORDER BY ts.paid DESC, ts.mgr_id),
           max(ts.paid) OVER (PARTITION BY m.e_manager_id) - min(ts.paid) OVER (PARTITION BY m.e_manager_id)
    FROM team_stats ts
    JOIN employee m ON m.e_emp_id = ts.mgr_id),
pairs(parent_id, pairs, salary_gap) AS (
    SELECT a.e_manager_id, count(*), max(abs(a.e_salary - b.e_salary))
    FROM employee a
    JOIN employee b ON a.e_manager_id = b.e_manager_id AND a.e_emp_id < b.e_emp_id
    WHERE a.e_level = 12 AND b.e_level = 12
    GROUP BY a.e_manager_id)
SELECT parent.e_name AS parent_manager,
       p.pairs,
       p.salary_gap,
       max(r.gap) AS largest_paid_gap,
       count(*) AS teams,
       count_if(r.size_rank < r.paid_rank) AS bigger_team_sold_less,
       max(r.deepest) AS deepest_team,
       sum(r.members) AS members,
       count(DISTINCT gp.e_emp_id) AS grandparents
FROM ranked r
JOIN pairs p ON p.parent_id = r.parent_id
JOIN employee parent ON parent.e_emp_id = r.parent_id
LEFT JOIN employee gp ON gp.e_emp_id = parent.e_manager_id
GROUP BY parent.e_emp_id, parent.e_name, p.pairs, p.salary_gap
ORDER BY p.pairs DESC, parent.e_emp_id
LIMIT 100
