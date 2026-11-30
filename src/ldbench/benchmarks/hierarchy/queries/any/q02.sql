-- Chain of command: from every employee on the 4 deepest levels up to the CEO (bottom-up recursion), with the
-- catalog sales of each employee's customers and of every manager on the chain. LEFT JOINs, the sales CTE read
-- twice, SUM / LAG / RANK windows, COALESCE. 17 joins.
WITH RECURSIVE chain(start_emp, emp_id, mgr_id, hops) AS (
    SELECT e_emp_id, e_emp_id, e_manager_id, 0 FROM employee WHERE e_level >= 27
    UNION ALL
    SELECT ch.start_emp, m.e_emp_id, m.e_manager_id, ch.hops + 1
    FROM chain ch
    JOIN employee m ON m.e_emp_id = ch.mgr_id),
owner_sales(emp_id, lines, paid, profit) AS (
    SELECT co.co_emp_id AS emp_id,
           count(*) AS lines,
           sum(cs.cs_net_paid) AS paid,
           sum(cs.cs_net_profit) AS profit
    FROM catalog_sales cs
    JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
    JOIN item i ON cs.cs_item_sk = i.i_item_sk
    JOIN customer c ON cs.cs_bill_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON cs.cs_bill_addr_sk = ca.ca_address_sk
    JOIN customer_demographics cd ON cs.cs_bill_cdemo_sk = cd.cd_demo_sk
    JOIN household_demographics hd ON cs.cs_bill_hdemo_sk = hd.hd_demo_sk
    JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
    JOIN warehouse w ON cs.cs_warehouse_sk = w.w_warehouse_sk
    JOIN promotion p ON cs.cs_promo_sk = p.p_promo_sk
    JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk
    WHERE d.d_year = 2000 AND d.d_qoy IN (2, 3)
    GROUP BY co.co_emp_id),
per_chain(start_emp, chain_length, chain_salary, chain_commission, own_paid, managers_paid,
                managers_with_sales) AS (
    SELECT ch.start_emp,
           max(ch.hops) AS chain_length,
           sum(m.e_salary) AS chain_salary,
           sum(COALESCE(m.e_commission, 0)) AS chain_commission,
           COALESCE(max(os.paid), 0) AS own_paid,
           COALESCE(sum(ms.paid), 0) AS managers_paid,
           count(ms.emp_id) AS managers_with_sales
    FROM chain ch
    JOIN employee m ON m.e_emp_id = ch.emp_id
    LEFT JOIN owner_sales os ON os.emp_id = ch.start_emp
    LEFT JOIN owner_sales ms ON ms.emp_id = ch.emp_id AND ch.hops > 0
    GROUP BY ch.start_emp)
SELECT st.e_emp_id,
       st.e_name,
       st.e_level,
       pc.chain_length,
       pc.chain_salary,
       pc.chain_commission,
       pc.own_paid,
       pc.managers_paid,
       pc.managers_with_sales,
       rank() OVER (PARTITION BY st.e_level ORDER BY pc.managers_paid DESC, st.e_emp_id) AS rank_in_level,
       lag(pc.own_paid) OVER (PARTITION BY st.e_level ORDER BY st.e_emp_id) AS previous_own_paid,
       sum(pc.own_paid) OVER (PARTITION BY st.e_level ORDER BY st.e_emp_id) AS running_own_paid
FROM per_chain pc
JOIN employee st ON st.e_emp_id = pc.start_emp
LEFT JOIN employee boss ON boss.e_emp_id = st.e_manager_id
LEFT JOIN customer_owner co ON co.co_emp_id = st.e_emp_id AND co.co_role = 'secondary'
WHERE co.co_customer_sk IS NULL OR boss.e_status <> 'contractor'
ORDER BY pc.managers_paid DESC, st.e_emp_id
LIMIT 100
