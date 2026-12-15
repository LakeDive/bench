## ldbench: cook-ice: recursive-index q02 fix (cook-ice-recursive-index) THOROUGH hierarchy SF1 vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 194.69 s | baseline | 78.04 s | baseline | 20 | 0 | 0 | 0 |
| change-7109566bdff752cf5d94b9d555364c/default (485-SNAPSHOT) | `github:shohamyamin/trino@7109566bdff752cf5d94b9d555364c7d639c5367` | 60.08 s | -78.1% | 34.01 s | -57.8% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-recursive-index` (`shohamyamin/trino@7109566bdff`): 2 commit(s)
  1. Index bounded recursive traversals over Iceberg snapshots (`1ea7c969981`)
  1. Keep upstream plan for unmatched recursive CTEs (`7109566bdff`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q04 | change-7109566bdff752cf5d94b9d555364c/default | -94.8% [-95%, -94%] | yes |
| q20 | change-7109566bdff752cf5d94b9d555364c/default | -94.1% [-95%, -94%] | yes |
| q08 | change-7109566bdff752cf5d94b9d555364c/default | -93.8% [-94%, -93%] | yes |
| q07 | change-7109566bdff752cf5d94b9d555364c/default | -93.4% [-94%, -93%] | yes |
| q16 | change-7109566bdff752cf5d94b9d555364c/default | -91.6% [-92%, -91%] | yes |
| q15 | change-7109566bdff752cf5d94b9d555364c/default | -91.5% [-92%, -91%] | yes |
| q18 | change-7109566bdff752cf5d94b9d555364c/default | -90.8% [-91%, -90%] | yes |
| q10 | change-7109566bdff752cf5d94b9d555364c/default | -89.5% [-91%, -88%] | yes |
| q11 | change-7109566bdff752cf5d94b9d555364c/default | -87.7% [-89%, -86%] | yes |
| q13 | change-7109566bdff752cf5d94b9d555364c/default | -87.2% [-88%, -86%] | yes |
| q19 | change-7109566bdff752cf5d94b9d555364c/default | -83.9% [-85%, -82%] | yes |
| q01 | change-7109566bdff752cf5d94b9d555364c/default | -82.3% [-83%, -80%] | yes |
| q14 | change-7109566bdff752cf5d94b9d555364c/default | -79.8% [-81%, -79%] | yes |
| q09 | change-7109566bdff752cf5d94b9d555364c/default | -10.9% [-14%, -5%] |  |
| q02 | change-7109566bdff752cf5d94b9d555364c/default | +14.0% [+6%, +22%] |  |

17 significant changes in total (16 faster, 1 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-7109566bdff752cf5d94b9d555364c/default | -88.4% [-89%, -88%] | yes |
| q08 | change-7109566bdff752cf5d94b9d555364c/default | -85.8% [-86%, -85%] | yes |
| q04 | change-7109566bdff752cf5d94b9d555364c/default | -84.1% [-85%, -83%] | yes |
| q10 | change-7109566bdff752cf5d94b9d555364c/default | -78.1% [-79%, -76%] | yes |
| q11 | change-7109566bdff752cf5d94b9d555364c/default | -76.3% [-78%, -75%] | yes |
| q01 | change-7109566bdff752cf5d94b9d555364c/default | -74.9% [-78%, -71%] | yes |
| q18 | change-7109566bdff752cf5d94b9d555364c/default | -73.2% [-75%, -72%] | yes |
| q13 | change-7109566bdff752cf5d94b9d555364c/default | -71.2% [-73%, -69%] | yes |
| q20 | change-7109566bdff752cf5d94b9d555364c/default | -69.9% [-71%, -69%] | yes |
| q16 | change-7109566bdff752cf5d94b9d555364c/default | -66.8% [-70%, -65%] | yes |
| q15 | change-7109566bdff752cf5d94b9d555364c/default | -56.9% [-58%, -56%] | yes |
| q14 | change-7109566bdff752cf5d94b9d555364c/default | -56.3% [-58%, -54%] | yes |
| q19 | change-7109566bdff752cf5d94b9d555364c/default | -39.2% [-41%, -37%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q18 | change-7109566bdff752cf5d94b9d555364c/default | 101.2 MB | 25.1 MB | -75.2% | yes |
| q15 | change-7109566bdff752cf5d94b9d555364c/default | 114.8 MB | 32.0 MB | -72.2% | yes |
| q11 | change-7109566bdff752cf5d94b9d555364c/default | 106.5 MB | 32.9 MB | -69.1% | yes |
| q10 | change-7109566bdff752cf5d94b9d555364c/default | 110.2 MB | 35.2 MB | -68.0% | yes |
| q07 | change-7109566bdff752cf5d94b9d555364c/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q08 | change-7109566bdff752cf5d94b9d555364c/default | 222.4 MB | 73.7 MB | -66.9% | yes |
| q13 | change-7109566bdff752cf5d94b9d555364c/default | 113.9 MB | 38.5 MB | -66.2% | yes |
| q01 | change-7109566bdff752cf5d94b9d555364c/default | 120.7 MB | 45.3 MB | -62.5% | yes |
| q20 | change-7109566bdff752cf5d94b9d555364c/default | 153.9 MB | 68.2 MB | -55.7% | yes |
| q14 | change-7109566bdff752cf5d94b9d555364c/default | 179.4 MB | 105.7 MB | -41.1% | yes |
| q04 | change-7109566bdff752cf5d94b9d555364c/default | 48.4 MB | 29.6 MB | -38.9% | yes |
| q16 | change-7109566bdff752cf5d94b9d555364c/default | 28.9 MB | 19.1 MB | -33.9% | yes |
| q19 | change-7109566bdff752cf5d94b9d555364c/default | 68.2 MB | 58.9 MB | -13.6% | yes |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
