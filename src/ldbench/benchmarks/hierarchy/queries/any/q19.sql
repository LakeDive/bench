-- Channel mix per level-4 geographic unit: the three channels are stacked in one CTE that is read twice (the sales
-- per unit and channel, and the customers who bought on at least two channels). Shares of the unit and of the
-- channel are window functions over the aggregate; the unit's subtree comes from a top-down recursion. 16 joins.
WITH RECURSIVE subtree(top_id, geo_id, depth) AS (
    SELECT geo_id, geo_id, 0 FROM geo_unit WHERE geo_level = 4
    UNION ALL
    SELECT sb.top_id, g.geo_id, sb.depth + 1
    FROM subtree sb
    JOIN geo_unit g ON g.geo_parent_id = sb.geo_id),
all_sales(channel, date_sk, item_sk, customer_sk, paid, profit) AS (
    SELECT 'store', ss_sold_date_sk, ss_item_sk, ss_customer_sk, ss_net_paid, ss_net_profit FROM store_sales
    UNION ALL
    SELECT 'catalog', cs_sold_date_sk, cs_item_sk, cs_bill_customer_sk, cs_net_paid, cs_net_profit FROM catalog_sales
    UNION ALL
    SELECT 'web', ws_sold_date_sk, ws_item_sk, ws_bill_customer_sk, ws_net_paid, ws_net_profit FROM web_sales),
multi_channel(customer_sk, channels) AS (
    SELECT a.customer_sk, count(DISTINCT a.channel)
    FROM all_sales a
    JOIN date_dim d ON a.date_sk = d.d_date_sk
    JOIN item i ON a.item_sk = i.i_item_sk
    WHERE d.d_year = 2002 AND d.d_qoy = 4 AND i.i_current_price > 1 AND a.customer_sk IS NOT NULL
    GROUP BY a.customer_sk),
unit_channel(top_id, channel, lines, customers, multi_channel_customers, paid, profit) AS (
    SELECT sb.top_id, a.channel, count(*), count(DISTINCT a.customer_sk),
           count(DISTINCT CASE WHEN mc.channels >= 2 THEN a.customer_sk END), sum(a.paid), sum(a.profit)
    FROM all_sales a
    JOIN date_dim d ON a.date_sk = d.d_date_sk
    JOIN customer c ON a.customer_sk = c.c_customer_sk
    JOIN customer_address ca ON c.c_current_addr_sk = ca.ca_address_sk
    JOIN address_geo ag ON ag.ag_address_sk = ca.ca_address_sk
    JOIN subtree sb ON sb.geo_id = ag.ag_geo_id
    JOIN item i ON a.item_sk = i.i_item_sk
    JOIN item_category ic ON ic.ic_item_sk = i.i_item_sk
    JOIN customer_demographics cd ON c.c_current_cdemo_sk = cd.cd_demo_sk
    JOIN household_demographics hd ON c.c_current_hdemo_sk = hd.hd_demo_sk
    JOIN income_band ib ON hd.hd_income_band_sk = ib.ib_income_band_sk
    LEFT JOIN multi_channel mc ON mc.customer_sk = a.customer_sk
    WHERE d.d_year = 2002 AND d.d_qoy = 4
    GROUP BY sb.top_id, a.channel)
SELECT g.geo_name AS unit,
       g.geo_kind,
       pg.geo_name AS parent_unit,
       uc.channel,
       uc.lines,
       uc.customers,
       uc.multi_channel_customers,
       uc.paid,
       round(uc.paid / sum(uc.paid) OVER (PARTITION BY uc.top_id), 4) AS share_of_unit,
       round(uc.paid / sum(uc.paid) OVER (PARTITION BY uc.channel), 4) AS share_of_channel,
       rank() OVER (PARTITION BY uc.channel ORDER BY uc.paid DESC, uc.top_id) AS rank_in_channel
FROM unit_channel uc
JOIN geo_unit g ON g.geo_id = uc.top_id
LEFT JOIN geo_unit pg ON pg.geo_id = g.geo_parent_id
ORDER BY rank_in_channel, uc.channel, uc.top_id
LIMIT 100
