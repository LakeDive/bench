-- Store sales rolled up to the divisions below the CEO (top-down recursion), the kind of geographic unit
-- and the kind of product category. 17 inner joins, fact table first (left-deep), ROLLUP, COUNT(DISTINCT), RANK.
WITH RECURSIVE division(div_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 3
    UNION ALL
    SELECT dv.div_id, e.e_emp_id, dv.depth + 1
    FROM division dv
    JOIN employee e ON e.e_manager_id = dv.emp_id)
SELECT divs.e_name AS division,
       gu.geo_kind,
       cat.cat_kind,
       count(*) AS lines,
       sum(ss.ss_quantity) AS quantity,
       sum(ss.ss_net_paid) AS paid,
       sum(ss.ss_net_profit) AS profit,
       count(DISTINCT c.c_customer_sk) AS customers,
       rank() OVER (PARTITION BY divs.e_name ORDER BY sum(ss.ss_net_paid) DESC) AS paid_rank
FROM store_sales ss
JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
JOIN item i ON ss.ss_item_sk = i.i_item_sk
JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN store s ON ss.ss_store_sk = s.s_store_sk
JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN division dv ON dv.emp_id = co.co_emp_id
JOIN employee divs ON divs.e_emp_id = dv.div_id
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN category cat ON cat.cat_id = ic.ic_cat_id
WHERE d.d_year = 2001 AND d.d_moy BETWEEN 1 AND 3
  AND ib.ib_upper_bound >= 30000
  AND s.s_state IN ('TN', 'GA', 'AL', 'SD', 'OH')
GROUP BY ROLLUP (divs.e_name, gu.geo_kind, cat.cat_kind)
ORDER BY divs.e_name NULLS LAST, gu.geo_kind NULLS LAST, cat.cat_kind NULLS LAST
LIMIT 300
