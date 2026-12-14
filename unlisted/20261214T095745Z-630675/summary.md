## ldbench: engine-cook: adjacent rank fusion over Iceberg

Testing: Screen a snapshot-backed rewrite of neighboring rank self-joins to window offsets. Check physical input and qualification answers.

TPC-DS (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 5.64 s | baseline | 7.40 s | baseline | 2 | 0 | 0 | 2 |
| change-366ecc480e5f58e14864d86514c1f3/default (485-SNAPSHOT) | `github:shohamyamin/trino@366ecc480e5f58e14864d86514c1f36a3eb6e884` | 3.18 s | -43.1% | 2.90 s | -60.0% | 2 | 0 | 0 | 2 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@366ecc480e5`: 1 commit(s)
  1. Fuse adjacent rank joins over repeated grouped Iceberg queries (`366ecc480e5`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-366ecc480e5f58e14864d86514c1f3/default | -44.7% [-62%, -35%] | yes |
| q57 | change-366ecc480e5f58e14864d86514c1f3/default | -41.5% [-52%, -35%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-366ecc480e5f58e14864d86514c1f3/default | -61.9% [-74%, -51%] | yes |
| q57 | change-366ecc480e5f58e14864d86514c1f3/default | -57.9% [-70%, -50%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q57 | change-366ecc480e5f58e14864d86514c1f3/default | 23.5 MB | 7.8 MB | -66.7% | yes |
| q47 | change-366ecc480e5f58e14864d86514c1f3/default | 53.0 MB | 17.7 MB | -66.7% | yes |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
