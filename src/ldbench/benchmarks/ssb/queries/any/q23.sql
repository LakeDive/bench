-- SSB Q2.3: O'Neil, O'Neil, Chen, Star Schema Benchmark, revision 3 (2009), section 3.1
-- the paper's SQL has a brand of Q2.2 (MFGR#2221); its text says MFGR#2339, and that no two queries read the same rows
select sum(lo_revenue), d_year, p_brand1
from lineorder, date, part, supplier
where lo_orderdate = d_datekey
and lo_partkey = p_partkey
and lo_suppkey = s_suppkey
and p_brand1 = 'MFGR#2339'
and s_region = 'EUROPE'
group by d_year, p_brand1
order by d_year, p_brand1;
