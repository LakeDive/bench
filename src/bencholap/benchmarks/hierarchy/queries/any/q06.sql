-- Manager chain without recursion: 16 self joins walk up the employee tree from level 20, the way a query written
-- for a fixed depth would. The per-owner sales CTE is read for the employee and for three of its managers. 22 joins.
WITH owner_totals(emp_id, customers, paid) AS (
    SELECT co.co_emp_id, count(DISTINCT co.co_customer_sk), sum(ss.ss_net_paid)
    FROM customer_owner co
    JOIN store_sales ss ON ss.ss_customer_sk = co.co_customer_sk
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    WHERE d.d_year = 2002
    GROUP BY co.co_emp_id)
SELECT m8.e_emp_id AS manager_8,
       m8.e_name,
       count(*) AS employees,
       count(DISTINCT m4.e_emp_id) AS managers_4,
       sum(e0.e_salary + m1.e_salary + m2.e_salary + m3.e_salary + m4.e_salary + m5.e_salary + m6.e_salary
           + m7.e_salary + m8.e_salary + m9.e_salary + m10.e_salary + m11.e_salary + m12.e_salary + m13.e_salary
           + m14.e_salary + m15.e_salary + m16.e_salary) AS chain_salary,
       COALESCE(sum(t0.paid), 0) AS own_paid,
       COALESCE(max(t4.paid), 0) AS best_manager_4_paid,
       COALESCE(max(t8.paid), 0) AS manager_8_paid,
       COALESCE(max(t12.customers), 0) AS manager_12_customers
FROM employee e0
JOIN employee m1 ON m1.e_emp_id = e0.e_manager_id
JOIN employee m2 ON m2.e_emp_id = m1.e_manager_id
JOIN employee m3 ON m3.e_emp_id = m2.e_manager_id
JOIN employee m4 ON m4.e_emp_id = m3.e_manager_id
JOIN employee m5 ON m5.e_emp_id = m4.e_manager_id
JOIN employee m6 ON m6.e_emp_id = m5.e_manager_id
JOIN employee m7 ON m7.e_emp_id = m6.e_manager_id
JOIN employee m8 ON m8.e_emp_id = m7.e_manager_id
JOIN employee m9 ON m9.e_emp_id = m8.e_manager_id
JOIN employee m10 ON m10.e_emp_id = m9.e_manager_id
JOIN employee m11 ON m11.e_emp_id = m10.e_manager_id
JOIN employee m12 ON m12.e_emp_id = m11.e_manager_id
JOIN employee m13 ON m13.e_emp_id = m12.e_manager_id
JOIN employee m14 ON m14.e_emp_id = m13.e_manager_id
JOIN employee m15 ON m15.e_emp_id = m14.e_manager_id
JOIN employee m16 ON m16.e_emp_id = m15.e_manager_id
LEFT JOIN owner_totals t0 ON t0.emp_id = e0.e_emp_id
LEFT JOIN owner_totals t4 ON t4.emp_id = m4.e_emp_id
LEFT JOIN owner_totals t8 ON t8.emp_id = m8.e_emp_id
LEFT JOIN owner_totals t12 ON t12.emp_id = m12.e_emp_id
WHERE e0.e_level = 20
GROUP BY m8.e_emp_id, m8.e_name
ORDER BY employees DESC, m8.e_emp_id
LIMIT 100
