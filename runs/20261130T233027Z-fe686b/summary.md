## ldbench: Final PR check: TopN dynamic filter (pr/iceberg-topn-dynamic-filter) vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned, sorted, date-partitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default/unpartitioned (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 34.60 s | baseline | 84.34 s | baseline | 43 | 0 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/default/sorted (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 46.74 s | +66.3% | 109.65 s | +86.1% | 43 | 0 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/default/date-partitioned (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 35.09 s | -5.0% | 84.21 s | -13.3% | 43 | 0 | 0 | 0 |
| change-bc4147977a779bc8ba6f7d4bc2813c/default/unpartitioned (485-SNAPSHOT) | `github:shohamyamin/trino@bc4147977a779bc8ba6f7d4bc2813cea65f35c39` | 35.21 s | +1.8% | 85.30 s | +1.0% | 43 | 0 | 0 | 0 |
| change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted (485-SNAPSHOT) | `github:shohamyamin/trino@bc4147977a779bc8ba6f7d4bc2813cea65f35c39` | 46.46 s | +63.3% | 109.10 s | +83.7% | 43 | 0 | 0 | 0 |
| change-bc4147977a779bc8ba6f7d4bc2813c/default/date-partitioned (485-SNAPSHOT) | `github:shohamyamin/trino@bc4147977a779bc8ba6f7d4bc2813cea65f35c39` | 34.22 s | -7.4% | 80.96 s | -16.9% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/iceberg-topn-dynamic-filter` (`shohamyamin/trino@bc4147977a7`): 3 commit(s)
  1. Use Parquet statistics for timestamptz (`ab4d9f6cebf`)
  1. Publish TopN boundary as dynamic filter (`ef801487c1b`)
  1. Prune Iceberg row groups with TopN filters (`bc4147977a7`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +156.3% [+100%, +203%] | yes |
| q25 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +159.4% [+128%, +184%] | yes |
| q11 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +165.7% [+107%, +204%] | yes |
| q10 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +174.8% [+137%, +212%] | yes |
| q07 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +179.4% [+156%, +247%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +182.1% [+168%, +250%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +187.3% [+142%, +227%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +209.9% [+143%, +279%] | yes |
| q03 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +212.7% [+148%, +260%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +225.4% [+169%, +291%] | yes |
| q06 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +243.8% [+186%, +303%] | yes |
| q19 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +248.3% [+157%, +288%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +260.5% [+165%, +295%] | yes |
| q01 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +320.7% [+256%, +391%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +333.1% [+293%, +422%] | yes |

106 significant changes in total (22 faster, 84 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q41 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +190.9% [+182%, +199%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +249.9% [+233%, +631%] | yes |
| q03 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +271.1% [+251%, +673%] | yes |
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +289.3% [+181%, +305%] | yes |
| q11 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +298.5% [+193%, +307%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +301.4% [+241%, +342%] | yes |
| q10 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +307.3% [+241%, +333%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +399.0% [+381%, +421%] | yes |
| q06 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +419.5% [+401%, +443%] | yes |
| q07 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +520.6% [+471%, +572%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +534.2% [+478%, +582%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +710.4% [+404%, +801%] | yes |
| q19 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +742.9% [+424%, +820%] | yes |
| q01 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | +781.0% [+599%, +888%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +795.2% [+702%, +927%] | yes |

121 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q35 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 13.7 MB | 45.8 MB | +234.1% | yes |
| q02 | baseline-9416c945ebc47ccf026557e5455c57/default/date-partitioned | 3.0 MB | 10.3 MB | +240.4% | yes |
| q02 | change-bc4147977a779bc8ba6f7d4bc2813c/default/date-partitioned | 3.0 MB | 10.3 MB | +240.4% | yes |
| q09 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 24.2 MB | 94.3 MB | +289.4% | yes |
| q09 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 24.2 MB | 94.3 MB | +289.4% | yes |
| q29 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 2.7 MB | 35.1 MB | +1214.0% | yes |
| q29 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 2.7 MB | 35.1 MB | +1214.0% | yes |
| q02 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 3.0 MB | 71.2 MB | +2248.3% | yes |
| q02 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 3.0 MB | 71.2 MB | +2248.3% | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 620.9 kB | 33.2 MB | +5253.8% | yes |
| q01 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 620.9 kB | 33.2 MB | +5253.8% | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 620.9 kB | 33.2 MB | +5253.8% | yes |
| q07 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 620.9 kB | 33.2 MB | +5253.8% | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 459.3 kB | 33.1 MB | +7103.7% | yes |
| q06 | change-bc4147977a779bc8ba6f7d4bc2813c/default/sorted | 459.3 kB | 33.1 MB | +7103.7% | yes |

**Result sets differ between configurations:** q03, q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
