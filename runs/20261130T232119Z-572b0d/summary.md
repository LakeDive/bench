## ldbench: Final PR check: unique-id grouping keys + join columnar build output vs upstream-9416c94

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 50.23 s | baseline | 117.92 s | baseline | 22 | 0 | 0 | 0 |
| change-f500ed3d3fdf0a68a3c2074dab2f8c/default (485-SNAPSHOT) | `github:shohamyamin/trino@f500ed3d3fdf0a68a3c2074dab2f8cf9fa75f547` | 47.86 s | -4.5% | 113.20 s | -3.4% | 22 | 0 | 0 | 0 |
| target2-a6820152d1ca925cb7b951c571ecbe/default (485-SNAPSHOT) | `github:shohamyamin/trino@a6820152d1ca925cb7b951c571ecbe63886dcaae` | 48.06 s | -3.4% | 113.08 s | -3.0% | 22 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/groupby-unique-id-keys` (`shohamyamin/trino@f500ed3d3fd`): 1 commit(s)
  1. Group decorrelated subqueries by unique id only (`f500ed3d3fd`)
- **target2** `pr/join-columnar-build-output` (`shohamyamin/trino@a6820152d1c`): 1 commit(s)
  1. Copy join build rows in bulk per build page (`a6820152d1c`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q13 | target2-a6820152d1ca925cb7b951c571ecbe/default | -37.7% [-41%, -32%] |  |
| q14 | target2-a6820152d1ca925cb7b951c571ecbe/default | -12.8% [-17%, -7%] |  |
| q09 | target2-a6820152d1ca925cb7b951c571ecbe/default | -10.6% [-16%, -5%] |  |
| q21 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -10.4% [-16%, -8%] | yes |
| q14 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -9.9% [-12%, -6%] |  |
| q10 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -8.0% [-12%, -2%] |  |
| q10 | target2-a6820152d1ca925cb7b951c571ecbe/default | -6.1% [-9%, -1%] |  |
| q04 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -5.9% [-12%, -1%] |  |
| q09 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -5.7% [-10%, -1%] |  |
| q07 | target2-a6820152d1ca925cb7b951c571ecbe/default | +8.5% [+1%, +12%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q13 | target2-a6820152d1ca925cb7b951c571ecbe/default | -30.4% [-32%, -26%] |  |
| q21 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -12.7% [-19%, -11%] | yes |
| q09 | target2-a6820152d1ca925cb7b951c571ecbe/default | -12.6% [-18%, -9%] |  |
| q04 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -10.6% [-15%, -2%] |  |
| q14 | target2-a6820152d1ca925cb7b951c571ecbe/default | -6.5% [-9%, -2%] |  |
| q11 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -5.1% [-9%, -2%] |  |

**Result sets differ between configurations:** q11

_Results are derived from TPC-H and are not comparable to published TPC-H results._
