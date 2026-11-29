-- Two recursions in one query: sales by the level-3 division (employee tree) and the level-2 product family (category
-- tree) of the sale, with CUBE over division, family and quarter. 17 joins.
WITH RECURSIVE division(div_id, emp_id, depth) AS (
    SELECT e_emp_id, e_emp_id, 0 FROM employee WHERE e_level = 3
    UNION ALL
    SELECT dv.div_id, e.e_emp_id, dv.depth + 1
    FROM division dv
    JOIN employee e ON e.e_manager_id = dv.emp_id),
family(fam_id, cat_id, depth) AS (
    SELECT cat_id, cat_id, 0 FROM category WHERE cat_level = 2
    UNION ALL
    SELECT f.fam_id, c.cat_id, f.depth + 1
    FROM family f
    JOIN category c ON c.cat_parent_id = f.cat_id)
SELECT dvs.e_name AS division,
       fam.cat_name AS family,
       d.d_qoy AS quarter,
       count(*) AS lines,
       sum(cs.cs_quantity) AS quantity,
       sum(cs.cs_net_paid) AS paid,
       sum(cs.cs_net_profit) AS profit,
       count(DISTINCT cs.cs_bill_customer_sk) AS customers,
       count(DISTINCT cs.cs_item_sk) AS items,
       grouping(dvs.e_name, fam.cat_name, d.d_qoy) AS grouping_id
FROM catalog_sales cs
JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
JOIN item i ON cs.cs_item_sk = i.i_item_sk
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN family f ON f.cat_id = ic.ic_cat_id
JOIN category fam ON fam.cat_id = f.fam_id
JOIN customer c ON cs.cs_bill_customer_sk = c.c_customer_sk
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
JOIN division dv ON dv.emp_id = co.co_emp_id
JOIN employee dvs ON dvs.e_emp_id = dv.div_id
JOIN customer_address ca ON cs.cs_bill_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON cs.cs_bill_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON cs.cs_bill_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN warehouse w ON cs.cs_warehouse_sk = w.w_warehouse_sk
JOIN promotion p ON cs.cs_promo_sk = p.p_promo_sk
WHERE d.d_year = 2001 AND cd.cd_marital_status <> 'U'
GROUP BY CUBE (dvs.e_name, fam.cat_name, d.d_qoy)
ORDER BY grouping_id, division NULLS FIRST, family NULLS FIRST, quarter NULLS FIRST
LIMIT 300
