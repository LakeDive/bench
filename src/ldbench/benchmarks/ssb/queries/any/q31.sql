-- SSB Q3.1: O'Neil, O'Neil, Chen, Star Schema Benchmark, revision 3 (2009), section 3.1
-- added: c_nation, s_nation at the end of ORDER BY, because two groups can have the same revenue
select c_nation, s_nation, d_year, sum(lo_revenue) as revenue
from customer, lineorder, supplier, date
where lo_custkey = c_custkey
and lo_suppkey = s_suppkey
and lo_orderdate = d_datekey
and c_region = 'ASIA' and s_region = 'ASIA'
and d_year >= 1992 and d_year <= 1997
group by c_nation, s_nation, d_year
order by d_year asc, revenue desc, c_nation, s_nation;
