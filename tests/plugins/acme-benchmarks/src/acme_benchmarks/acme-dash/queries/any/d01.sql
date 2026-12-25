-- Revenue and order count by customer region and year (2 joins)
SELECT
    c.c_region,
    d.d_year,
    SUM(lo.lo_revenue) AS revenue,
    COUNT(*) AS orders
FROM lineorder lo
JOIN customer c ON lo.lo_custkey = c.c_custkey
JOIN date d ON lo.lo_orderdate = d.d_datekey
WHERE d.d_year BETWEEN 1994 AND 1996
GROUP BY c.c_region, d.d_year
ORDER BY c.c_region, d.d_year
