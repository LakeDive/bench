## ldbench: Trino shared fragments: estimate composite exchange partitioning

Testing: Screen a composite partitioning estimate for aggregations feeding windows. Compare plans and input bytes as well as CPU to detect loss of shared aggregation when a shuffle is removed.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 22.44 s | baseline | 56.41 s | baseline | 3 | 0 | 0 | 0 |
| change-6efdd97a4dd00c6380d16fda278265/default (485-SNAPSHOT) | `github:shohamyamin/trino@6efdd97a4dd00c6380d16fda278265e587dc251f` | 33.34 s | +78.4% | 91.85 s | +86.1% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@6efdd97a4dd`: 1 commit(s)
  1. Use tuple NDV bound for parent partitioning (`6efdd97a4dd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q57 | change-6efdd97a4dd00c6380d16fda278265/default | +143.2% [+114%, +150%] | yes |
| q47 | change-6efdd97a4dd00c6380d16fda278265/default | +153.0% [+152%, +180%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q14 | change-6efdd97a4dd00c6380d16fda278265/default | -13.9% [-20%, -7%] |  |
| q57 | change-6efdd97a4dd00c6380d16fda278265/default | +161.1% [+137%, +165%] | yes |
| q47 | change-6efdd97a4dd00c6380d16fda278265/default | +187.0% [+179%, +194%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q57 | change-6efdd97a4dd00c6380d16fda278265/default | 63.9 MB | 189.7 MB | +196.7% | yes |
| q47 | change-6efdd97a4dd00c6380d16fda278265/default | 133.8 MB | 399.3 MB | +198.4% | yes |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
