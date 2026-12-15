## ldbench: cook-ice: index recursive traversals (cook-ice-recursive-index) THOROUGH hierarchy SF1 vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 156.21 s | baseline | 57.30 s | baseline | 20 | 0 | 0 | 0 |
| change-1ea7c969981debb8eb22b7c979c7bc/default (485-SNAPSHOT) | `github:shohamyamin/trino@1ea7c969981debb8eb22b7c979c7bcc3b9972d8d` | 46.55 s | -78.8% | 24.38 s | -59.7% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-recursive-index` (`shohamyamin/trino@1ea7c969981`): 1 commit(s)
  1. Index bounded recursive traversals over Iceberg snapshots (`1ea7c969981`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | -95.3% [-96%, -95%] | yes |
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | -94.7% [-95%, -94%] | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | -94.4% [-95%, -94%] | yes |
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | -94.1% [-94%, -94%] | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | -92.6% [-93%, -92%] | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | -91.5% [-92%, -91%] | yes |
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | -90.7% [-92%, -90%] | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | -90.4% [-91%, -90%] | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | -88.0% [-89%, -87%] | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | -85.8% [-87%, -85%] | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | -84.3% [-85%, -83%] | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | -83.2% [-85%, -82%] | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | -80.6% [-82%, -78%] | yes |
| q17 | change-1ea7c969981debb8eb22b7c979c7bc/default | -14.1% [-18%, -7%] | yes |
| q02 | change-1ea7c969981debb8eb22b7c979c7bc/default | +13.6% [+9%, +21%] | yes |

17 significant changes in total (16 faster, 1 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | -88.2% [-89%, -88%] | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | -86.0% [-87%, -86%] | yes |
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | -84.9% [-86%, -84%] | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | -79.8% [-82%, -78%] | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | -76.5% [-78%, -75%] | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | -76.1% [-79%, -72%] | yes |
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | -75.1% [-76%, -74%] | yes |
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | -73.3% [-74%, -73%] | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | -71.9% [-72%, -71%] | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | -70.8% [-73%, -69%] | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | -60.3% [-62%, -59%] | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | -59.4% [-60%, -59%] | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | -44.8% [-47%, -44%] | yes |
| q17 | change-1ea7c969981debb8eb22b7c979c7bc/default | -6.6% [-11%, -2%] | yes |
| q02 | change-1ea7c969981debb8eb22b7c979c7bc/default | +9.7% [+4%, +17%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | 101.2 MB | 25.1 MB | -75.2% | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | 115.2 MB | 32.0 MB | -72.3% | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | 106.5 MB | 32.9 MB | -69.1% | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | 110.3 MB | 35.2 MB | -68.1% | yes |
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | 113.9 MB | 38.5 MB | -66.2% | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | 120.7 MB | 45.3 MB | -62.5% | yes |
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | 153.9 MB | 68.2 MB | -55.7% | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | 179.5 MB | 105.7 MB | -41.1% | yes |
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | 48.4 MB | 29.6 MB | -38.9% | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | 28.9 MB | 19.1 MB | -33.9% | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | 68.8 MB | 58.9 MB | -14.3% | yes |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
