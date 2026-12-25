-- Top 10 part brands by net profit in 1995 (2 joins)
SELECT
    p.p_brand1,
    SUM(lo.lo_revenue - lo.lo_supplycost) AS profit
FROM lineorder lo
JOIN part p ON lo.lo_partkey = p.p_partkey
JOIN date d ON lo.lo_orderdate = d.d_datekey
WHERE d.d_year = 1995
GROUP BY p.p_brand1
ORDER BY profit DESC, p.p_brand1 ASC
LIMIT 10
