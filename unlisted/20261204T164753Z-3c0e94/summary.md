## ldbench: Trino shared partitioned output: page accounting regression screen

Testing: Check distributed execution and answers after counting shared partitioned output pages once until final release. This is a metrics fix, not a claimed speedup; screen normal and multi-consumer queries for regressions.

TPC-DS (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-distributed: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 2 worker(s), 4g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.76 s | baseline | 7.22 s | baseline | 4 | 0 | 0 | 4 |
| change-150da462bf33f0c3f01246dc9dcd34/default (485-SNAPSHOT) | `github:shohamyamin/trino@150da462bf33f0c3f01246dc9dcd34f41d89f7c4` | 9.14 s | +1.3% | 8.16 s | +6.3% | 4 | 0 | 0 | 4 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@150da462bf3`: 1 commit(s)
  1. Count shared partitioned output pages once (`150da462bf3`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
