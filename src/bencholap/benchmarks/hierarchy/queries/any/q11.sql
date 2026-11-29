-- Range joins: a sale only counts for the owner once the customer was assigned to them (co_assigned_date <= sale date),
-- the customer's purchase estimate is matched to an income band by range, and employees are put into salary bands from
-- a VALUES list. Level-6 managers above the owners come from a top-down recursion. 17 joins, three of them non-equi.
WITH RECURSIVE subtree(mgr_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 6
    UNION ALL
    SELECT st.mgr_id, e.e_emp_id, st.depth + 1
    FROM subtree st
    JOIN employee e ON e.e_manager_id = st.emp_id),
salary_band(band, low, high) AS (
    SELECT * FROM (VALUES ('A', 0, 40000), ('B', 40000, 80000), ('C', 80000, 120000), ('D', 120000, 1000000))
        AS t(band, low, high))
SELECT mgr.e_emp_id AS manager_id,
       sb.band AS salary_band,
       ib.ib_income_band_sk AS income_band,
       count(*) AS lines,
       count(DISTINCT c.c_customer_sk) AS customers,
       sum(ss.ss_net_paid) AS paid,
       sum(CASE WHEN d.d_date < co.co_assigned_date + INTERVAL '90' DAY THEN ss.ss_net_paid ELSE 0 END) AS paid_first_90_days,
       min(d.d_date) AS first_sale,
       max(d.d_date) AS last_sale
FROM store_sales ss
JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_assigned_date <= d.d_date
JOIN employee owner ON owner.e_emp_id = co.co_emp_id
JOIN salary_band sb ON owner.e_salary >= sb.low AND owner.e_salary < sb.high
JOIN subtree st ON st.emp_id = owner.e_emp_id
JOIN employee mgr ON mgr.e_emp_id = st.mgr_id
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN income_band ib ON cd.cd_purchase_estimate >= ib.ib_lower_bound AND cd.cd_purchase_estimate < ib.ib_upper_bound
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN item i ON ss.ss_item_sk = i.i_item_sk
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN store s ON ss.ss_store_sk = s.s_store_sk
JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
WHERE d.d_year = 2000 AND d.d_moy BETWEEN 6 AND 8 AND hd.hd_vehicle_count >= 1
GROUP BY mgr.e_emp_id, sb.band, ib.ib_income_band_sk
ORDER BY paid DESC, manager_id, salary_band, income_band
LIMIT 100
