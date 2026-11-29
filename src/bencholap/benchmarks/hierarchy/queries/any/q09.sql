-- Sales per item category of the three channels. Each channel is aggregated on its own (5 joins each) and the three
-- are combined with FULL OUTER JOINs; the items are then RIGHT JOINed to their (optional) category and LEFT JOINed to
-- the level-2 category found by a top-down recursion. Items without a category fall into one group. 22 joins.
WITH RECURSIVE tree(cat_id, top_id, depth) AS (
    SELECT cat_id, cat_id, 0 FROM category WHERE cat_level = 2
    UNION ALL
    SELECT c.cat_id, t.top_id, t.depth + 1
    FROM tree t
    JOIN category c ON c.cat_parent_id = t.cat_id),
store_items(item_sk, paid, lines) AS (
    SELECT ss.ss_item_sk, sum(ss.ss_net_paid), count(*)
    FROM store_sales ss
    JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
    JOIN customer c ON ss.ss_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN promotion p ON ss.ss_promo_sk = p.p_promo_sk
    JOIN store s ON ss.ss_store_sk = s.s_store_sk
    WHERE d.d_year = 2001 GROUP BY ss.ss_item_sk),
catalog_items(item_sk, paid, lines) AS (
    SELECT cs.cs_item_sk, sum(cs.cs_net_paid), count(*)
    FROM catalog_sales cs
    JOIN date_dim d ON cs.cs_sold_date_sk = d.d_date_sk
    JOIN customer c ON cs.cs_bill_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN promotion p ON cs.cs_promo_sk = p.p_promo_sk
    JOIN warehouse w ON cs.cs_warehouse_sk = w.w_warehouse_sk
    WHERE d.d_year = 2001 GROUP BY cs.cs_item_sk),
web_items(item_sk, paid, lines) AS (
    SELECT ws.ws_item_sk, sum(ws.ws_net_paid), count(*)
    FROM web_sales ws
    JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
    JOIN customer c ON ws.ws_bill_customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN promotion p ON ws.ws_promo_sk = p.p_promo_sk
    JOIN warehouse w ON ws.ws_warehouse_sk = w.w_warehouse_sk
    WHERE d.d_year = 2001 GROUP BY ws.ws_item_sk)
SELECT COALESCE(top.cat_name, '(uncategorized)') AS top_category,
       count(DISTINCT i.i_item_sk) AS items,
       count(DISTINCT ic.ic_cat_id) AS categories,
       sum(COALESCE(si.paid, 0)) AS store_paid,
       sum(COALESCE(ci.paid, 0)) AS catalog_paid,
       sum(COALESCE(wi.paid, 0)) AS web_paid,
       sum(COALESCE(si.lines, 0) + COALESCE(ci.lines, 0) + COALESCE(wi.lines, 0)) AS lines,
       sum(CASE WHEN si.item_sk IS NOT NULL AND ci.item_sk IS NOT NULL AND wi.item_sk IS NOT NULL THEN 1 ELSE 0 END) AS all_channel_items
FROM store_items si
FULL OUTER JOIN catalog_items ci ON si.item_sk = ci.item_sk
FULL OUTER JOIN web_items wi ON COALESCE(si.item_sk, ci.item_sk) = wi.item_sk
RIGHT JOIN item i ON i.i_item_sk = COALESCE(si.item_sk, ci.item_sk, wi.item_sk)
LEFT JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
LEFT JOIN tree t ON t.cat_id = ic.ic_cat_id
LEFT JOIN category top ON top.cat_id = t.top_id
GROUP BY COALESCE(top.cat_name, '(uncategorized)')
ORDER BY top_category
