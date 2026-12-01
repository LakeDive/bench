## ldbench: Final PR check: unique-id grouping keys (pr/groupby-unique-id-keys) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 201.32 s | baseline | 542.45 s | baseline | 99 | 0 | 0 | 0 |
| change-f500ed3d3fdf0a68a3c2074dab2f8c/default (485-SNAPSHOT) | `github:shohamyamin/trino@f500ed3d3fdf0a68a3c2074dab2f8cf9fa75f547` | 203.72 s | +0.5% | 549.09 s | +1.0% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/groupby-unique-id-keys` (`shohamyamin/trino@f500ed3d3fd`): 1 commit(s)
  1. Group decorrelated subqueries by unique id only (`f500ed3d3fd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q27 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -12.1% [-15%, -8%] |  |
| q28 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -8.8% [-13%, -5%] |  |
| q43 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -7.0% [-11%, -1%] |  |
| q31 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | -6.2% [-10%, -0%] |  |
| q48 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +7.2% [+1%, +11%] |  |
| q53 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +7.6% [+5%, +19%] |  |
| q49 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +10.6% [+5%, +14%] |  |
| q83 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +13.8% [+1%, +28%] |  |
| q50 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +14.2% [+5%, +21%] |  |
| q56 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +15.3% [+4%, +27%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q83 | change-f500ed3d3fdf0a68a3c2074dab2f8c/default | +25.5% [+0%, +51%] |  |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
