-- SSB Q1.3: O'Neil, O'Neil, Chen, Star Schema Benchmark, revision 3 (2009), section 3.1
-- the paper's SQL repeats the quantities of Q1.2 (26 to 35); its text (36 to 40) and its filter factor (0.1) are used here
select sum(lo_extendedprice*lo_discount) as revenue
from lineorder, date
where lo_orderdate = d_datekey
and d_weeknuminyear = 6
and d_year = 1994
and lo_discount between 5 and 7
and lo_quantity between 36 and 40;
