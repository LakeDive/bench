-- SSB Q1.2: O'Neil, O'Neil, Chen, Star Schema Benchmark, revision 3 (2009), section 3.1
select sum(lo_extendedprice*lo_discount) as revenue
from lineorder, date
where lo_orderdate = d_datekey
and d_yearmonthnum = 199401
and lo_discount between 4 and 6
and lo_quantity between 26 and 35;
