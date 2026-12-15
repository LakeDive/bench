## ldbench: cook-ice: index recursive traversals (cook-ice-recursive-index) + step index bounds (cook-ice-step-index) vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 129.58 s | baseline | 49.36 s | baseline | 20 | 0 | 0 | 0 |
| change-1ea7c969981debb8eb22b7c979c7bc/default (485-SNAPSHOT) | `github:shohamyamin/trino@1ea7c969981debb8eb22b7c979c7bcc3b9972d8d` | 42.21 s | -76.3% | 22.41 s | -57.2% | 20 | 0 | 0 | 0 |
| target2-db766d17e8e9dce7a038e7c6032f2e/default (485-SNAPSHOT) | `github:shohamyamin/trino@db766d17e8e9dce7a038e7c6032f2eed853b0c2f` | 121.23 s | -9.1% | 49.45 s | -1.7% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-recursive-index` (`shohamyamin/trino@1ea7c969981`): 1 commit(s)
  1. Index bounded recursive traversals over Iceberg snapshots (`1ea7c969981`)
- **target2** `cook-ice-step-index` (`shohamyamin/trino@db766d17e8e`): 3 commit(s)
  1. Index independent inputs for recursive parent joins (`c95aafc584e`)
  1. Guard recursive step indexes against memory pressure (`a60c0bcd1d0`)
  1. Bound recursive index capacity per level (`db766d17e8e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | -93.8% [-94%, -93%] | yes |
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | -93.5% [-94%, -91%] | yes |
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | -93.0% [-94%, -92%] | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | -92.4% [-93%, -92%] | yes |
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | -90.4% [-91%, -89%] | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | -90.1% [-91%, -88%] | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | -89.2% [-91%, -88%] | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | -88.2% [-90%, -86%] | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | -86.2% [-87%, -84%] | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | -85.2% [-87%, -84%] | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | -80.8% [-83%, -77%] | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | -80.1% [-84%, -75%] | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | -79.8% [-82%, -77%] | yes |
| q05 | target2-db766d17e8e9dce7a038e7c6032f2e/default | -56.2% [-58%, -53%] | yes |
| q02 | target2-db766d17e8e9dce7a038e7c6032f2e/default | -51.9% [-55%, -46%] | yes |

19 significant changes in total (18 faster, 1 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | -88.3% [-89%, -88%] | yes |
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | -86.0% [-88%, -82%] | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | -84.4% [-85%, -84%] | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | -78.6% [-81%, -73%] | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | -73.8% [-80%, -65%] | yes |
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | -72.5% [-75%, -71%] | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | -71.5% [-75%, -69%] | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | -71.3% [-73%, -69%] | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | -69.4% [-72%, -66%] | yes |
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | -68.3% [-72%, -65%] | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | -61.8% [-64%, -58%] | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | -53.1% [-58%, -51%] | yes |
| q05 | target2-db766d17e8e9dce7a038e7c6032f2e/default | -39.3% [-46%, -36%] | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | -38.6% [-43%, -33%] | yes |
| q02 | target2-db766d17e8e9dce7a038e7c6032f2e/default | -14.3% [-26%, -1%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q18 | change-1ea7c969981debb8eb22b7c979c7bc/default | 101.2 MB | 25.1 MB | -75.2% | yes |
| q15 | change-1ea7c969981debb8eb22b7c979c7bc/default | 115.2 MB | 32.0 MB | -72.3% | yes |
| q11 | change-1ea7c969981debb8eb22b7c979c7bc/default | 106.5 MB | 32.9 MB | -69.1% | yes |
| q10 | change-1ea7c969981debb8eb22b7c979c7bc/default | 110.4 MB | 35.2 MB | -68.1% | yes |
| q07 | change-1ea7c969981debb8eb22b7c979c7bc/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q08 | change-1ea7c969981debb8eb22b7c979c7bc/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q13 | change-1ea7c969981debb8eb22b7c979c7bc/default | 114.0 MB | 38.5 MB | -66.2% | yes |
| q01 | change-1ea7c969981debb8eb22b7c979c7bc/default | 120.7 MB | 45.3 MB | -62.5% | yes |
| q20 | change-1ea7c969981debb8eb22b7c979c7bc/default | 153.3 MB | 68.2 MB | -55.5% | yes |
| q14 | change-1ea7c969981debb8eb22b7c979c7bc/default | 179.5 MB | 105.7 MB | -41.1% | yes |
| q04 | change-1ea7c969981debb8eb22b7c979c7bc/default | 48.6 MB | 29.6 MB | -39.2% | yes |
| q16 | change-1ea7c969981debb8eb22b7c979c7bc/default | 28.9 MB | 19.1 MB | -34.0% | yes |
| q19 | change-1ea7c969981debb8eb22b7c979c7bc/default | 68.5 MB | 58.9 MB | -14.0% | yes |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
