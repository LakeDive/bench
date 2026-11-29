-- Customers spending more than the average of their level-6 geographic subtree and in the top decile of all customers
-- (top-down recursion; the averages and deciles are window functions over one read of the recursion). The sales CTE
-- is read twice: web sales per customer, and the customers who also bought from the catalog. 15 joins.
WITH RECURSIVE subtree(top_id, geo_id, depth) AS (
    SELECT geo_id, geo_id, 0 FROM geo_unit WHERE geo_level = 6
    UNION ALL
    SELECT sb.top_id, g.geo_id, sb.depth + 1
    FROM subtree sb
    JOIN geo_unit g ON g.geo_parent_id = sb.geo_id),
cust_paid(customer_sk, paid, lines) AS (
    SELECT ws.ws_bill_customer_sk, sum(ws.ws_net_paid), count(*)
    FROM web_sales ws
    JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
    JOIN item i ON ws.ws_item_sk = i.i_item_sk
    WHERE d.d_year = 2001 AND ws.ws_bill_customer_sk IS NOT NULL
    GROUP BY ws.ws_bill_customer_sk),
catalog_buyers(customer_sk) AS (
    SELECT DISTINCT cs.cs_bill_customer_sk
    FROM catalog_sales cs
    JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
    WHERE d.d_year = 2001 AND cs.cs_bill_customer_sk IS NOT NULL),
ranked(customer_sk, top_id, paid, lines, subtree_avg, decile, also_catalog) AS (
    SELECT cp.customer_sk, sb.top_id, cp.paid, cp.lines,
           avg(cp.paid) OVER (PARTITION BY sb.top_id),
           ntile(10) OVER (ORDER BY cp.paid DESC, cp.customer_sk),
           cb.customer_sk
    FROM cust_paid cp
    JOIN customer c ON c.c_customer_sk = cp.customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
    JOIN subtree sb ON sb.geo_id = ag.ag_geo_id
    LEFT JOIN catalog_buyers cb ON cb.customer_sk = cp.customer_sk)
SELECT top.geo_name AS top_unit,
       count(*) AS customers,
       count(r.also_catalog) AS also_catalog,
       sum(r.paid) AS paid,
       sum(r.lines) AS lines,
       count(DISTINCT cd.cd_education_status) AS education_levels,
       max(ib.ib_upper_bound) AS top_income_bound,
       count(co.co_customer_sk) AS owned_customers
FROM ranked r
JOIN geo_unit top ON top.geo_id = r.top_id
JOIN customer c ON c.c_customer_sk = r.customer_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
LEFT JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
WHERE r.paid > r.subtree_avg AND r.decile <= 3
GROUP BY top.geo_id, top.geo_name
ORDER BY customers DESC, top.geo_id
LIMIT 100
