-- Customers in deep geographic units (bottom-up recursion to the root) without a primary owner (anti join through a
-- LEFT JOIN) who bought in all three channels (three EXISTS semi joins) and never returned anything (NOT EXISTS anti
-- join). 15 joins including the sub-queries.
WITH RECURSIVE up(start_geo, geo_id, parent_id, hops) AS (
    SELECT geo_id, geo_id, geo_parent_id, 0 FROM geo_unit WHERE geo_level >= 18
    UNION ALL
    SELECT u.start_geo, g.geo_id, g.geo_parent_id, u.hops + 1
    FROM up u
    JOIN geo_unit g ON g.geo_id = u.parent_id),
chain_info(start_geo, depth, cumulative_tax, taxed_units) AS (
    SELECT u.start_geo, count(*), sum(COALESCE(g.geo_tax_rate, 0)), count(g.geo_tax_rate)
    FROM up u
    JOIN geo_unit g ON g.geo_id = u.geo_id
    GROUP BY u.start_geo)
SELECT ci.depth,
       ib.ib_income_band_sk AS income_band,
       count(*) AS customers,
       count(DISTINCT ca.ca_state) AS states,
       count(DISTINCT gu.geo_id) AS geo_units,
       round(sum(ci.cumulative_tax), 4) AS tax_sum,
       max(ci.taxed_units) AS max_taxed_units,
       sum(CASE WHEN co2.co_customer_sk IS NULL THEN 0 ELSE 1 END) AS with_secondary_owner
FROM customer c
JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
JOIN chain_info ci ON ci.start_geo = gu.geo_id
LEFT JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk AND co.co_role = 'primary'
LEFT JOIN customer_owner co2 ON co2.co_customer_sk = c.c_customer_sk AND co2.co_role = 'secondary'
WHERE co.co_customer_sk IS NULL
  AND EXISTS (SELECT 1 FROM store_sales ss JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
              WHERE ss.ss_customer_sk = c.c_customer_sk AND d.d_year = 2001)
  AND EXISTS (SELECT 1 FROM catalog_sales cs JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
              WHERE cs.cs_bill_customer_sk = c.c_customer_sk AND d.d_year BETWEEN 2000 AND 2002)
  AND EXISTS (SELECT 1 FROM web_sales ws JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
              WHERE ws.ws_bill_customer_sk = c.c_customer_sk AND d.d_year BETWEEN 1999 AND 2003)
  AND NOT EXISTS (SELECT 1 FROM store_returns sr JOIN item i ON sr.sr_item_sk = i.i_item_sk
                  WHERE sr.sr_customer_sk = c.c_customer_sk AND i.i_current_price > 95)
GROUP BY ci.depth, ib.ib_income_band_sk
ORDER BY ci.depth, ib.ib_income_band_sk
