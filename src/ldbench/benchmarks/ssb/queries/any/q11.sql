-- SSB Q1.1: O'Neil, O'Neil, Chen, Star Schema Benchmark, revision 3 (2009), section 3.1
select sum(lo_extendedprice*lo_discount) as revenue
from lineorder, date
where lo_orderdate = d_datekey
and d_year = 1993
and lo_discount between 1 and 3
and lo_quantity < 25;
