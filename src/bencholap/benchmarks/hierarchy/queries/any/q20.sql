-- Everything at once: two recursions (divisions of the employee tree and regions of the geography), the three sales
-- channels stacked in one CTE, the store returns and the dimension tables, 21 joins. ROLLUP over division, category
-- kind and region, a DISTINCT count, COALESCE for customers without returns or second owner, and RANK.
WITH RECURSIVE division(div_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 3
    UNION ALL
    SELECT dv.div_id, e.e_emp_id, dv.depth + 1
    FROM division dv
    JOIN employee e ON e.e_manager_id = dv.emp_id),
region(reg_id, geo_id, depth) AS (
    SELECT geo_id, geo_id, 0 FROM geo_unit WHERE geo_level = 3
    UNION ALL
    SELECT r.reg_id, g.geo_id, r.depth + 1
    FROM region r
    JOIN geo_unit g ON g.geo_parent_id = r.geo_id),
all_sales(channel, date_sk, item_sk, customer_sk, hdemo_sk, paid, profit) AS (
    SELECT 'store', ss_sold_date_sk, ss_item_sk, ss_customer_sk, ss_hdemo_sk, ss_net_paid, ss_net_profit FROM store_sales
    UNION ALL
    SELECT 'catalog', cs_sold_date_sk, cs_item_sk, cs_bill_customer_sk, cs_bill_hdemo_sk, cs_net_paid, cs_net_profit
    FROM catalog_sales
    UNION ALL
    SELECT 'web', ws_sold_date_sk, ws_item_sk, ws_bill_customer_sk, ws_bill_hdemo_sk, ws_net_paid, ws_net_profit
    FROM web_sales),
returned(customer_sk, returned_amt) AS (
    SELECT sr.sr_customer_sk, sum(sr.sr_return_amt)
    FROM store_returns sr
    JOIN date_dim rd ON sr.sr_returned_date_sk = rd.d_date_sk
    WHERE rd.d_year = 2001
    GROUP BY sr.sr_customer_sk)
SELECT dvs.e_name AS division,
       fam.cat_kind AS category_kind,
       reg.geo_name AS region,
       count(*) AS lines,
       count(DISTINCT a.customer_sk) AS customers,
       sum(a.paid) AS paid,
       sum(a.profit) AS profit,
       sum(COALESCE(r.returned_amt, 0)) AS returned,
       count(o2.e_emp_id) AS lines_with_second_owner,
       rank() OVER (PARTITION BY dvs.e_name, fam.cat_kind ORDER BY sum(a.paid) DESC) AS region_rank
FROM all_sales a
JOIN date_dim d ON a.date_sk = d.d_date_sk
JOIN item i ON a.item_sk = i.i_item_sk
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN category fam ON fam.cat_id = ic.ic_cat_id
JOIN customer c ON a.customer_sk = c.c_customer_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN division dv ON dv.emp_id = co.co_emp_id
JOIN employee dvs ON dvs.e_emp_id = dv.div_id
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN region rg ON rg.geo_id = ag.ag_geo_id
JOIN geo_unit reg ON reg.geo_id = rg.reg_id
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON a.hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
LEFT JOIN returned r ON r.customer_sk = c.c_customer_sk
LEFT JOIN customer_owner co2 ON co2.co_customer_sk = c.c_customer_sk AND co2.co_role = 'secondary'
LEFT JOIN employee o2 ON o2.e_emp_id = co2.co_emp_id
WHERE d.d_year = 2001 AND d.d_moy = 12
GROUP BY ROLLUP (dvs.e_name, fam.cat_kind, reg.geo_name)
ORDER BY dvs.e_name NULLS LAST, fam.cat_kind NULLS LAST, region_rank, reg.geo_name NULLS LAST
LIMIT 300
