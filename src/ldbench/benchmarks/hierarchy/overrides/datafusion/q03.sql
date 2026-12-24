-- DataFusion override of q03 (canonical: queries/any/q03.sql)
-- reason: DataFusion does not UNNEST an array of a row it joins (a lateral join), but does in a SELECT list. So the paths are exploded there, in a common table expression of their own, and the query joins that instead. The path has a name in its first SELECT, because DataFusion wants different names there.
-- Web sales attributed to every category on the path from the root to the item's category: top-down recursion
-- builds the path, UNNEST explodes it (a lateral join). HAVING, DENSE_RANK, COALESCE. 17 joins.
WITH RECURSIVE tree(cat_id, depth, path) AS (
    SELECT cat_id, 0, CAST(cat_id AS varchar) AS path FROM category WHERE cat_parent_id IS NULL
    UNION ALL
    SELECT c.cat_id, t.depth + 1, t.path || '/' || CAST(c.cat_id AS varchar)
    FROM tree t
    JOIN category c ON c.cat_parent_id = t.cat_id),
steps AS (
    SELECT cat_id, unnest(string_to_array(path, '/')) AS anc_id FROM tree)
SELECT anc.cat_id AS ancestor_id,
       anc.cat_name AS ancestor,
       anc.cat_level AS ancestor_level,
       COALESCE(anc.cat_margin, 0) AS margin,
       count(*) AS lines,
       count(DISTINCT ws.ws_item_sk) AS items,
       sum(ws.ws_net_paid) AS paid,
       sum(ws.ws_net_profit) AS profit,
       dense_rank() OVER (PARTITION BY anc.cat_level ORDER BY sum(ws.ws_net_paid) DESC) AS rank_in_level
FROM web_sales ws
JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
JOIN item i ON ws.ws_item_sk = i.i_item_sk
JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
JOIN steps p ON p.cat_id = ic.ic_cat_id
JOIN category anc ON anc.cat_id = CAST(p.anc_id AS integer)
JOIN customer c ON ws.ws_bill_customer_sk = c.c_customer_sk
JOIN customer_address ca ON ws.ws_bill_addr_sk = ca.ca_address_sk
JOIN customer_demographics cd ON ws.ws_bill_cdemo_sk = cd.cd_demo_sk
JOIN household_demographics hd ON ws.ws_bill_hdemo_sk = hd.hd_demo_sk
JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
JOIN warehouse w ON ws.ws_warehouse_sk = w.w_warehouse_sk
JOIN promotion p2 ON ws.ws_promo_sk = p2.p_promo_sk
JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
JOIN geo_unit gu ON gu.geo_id = ag.ag_geo_id
JOIN customer_owner co ON co.co_customer_sk = c.c_customer_sk
WHERE d.d_year = 2002 AND d.d_moy IN (4, 5, 6)
  AND cd.cd_marital_status IN ('M', 'S')
  AND gu.geo_level >= 5
GROUP BY anc.cat_id, anc.cat_name, anc.cat_level, anc.cat_margin
HAVING count(*) >= 50
ORDER BY anc.cat_level, rank_in_level, anc.cat_id
LIMIT 200
