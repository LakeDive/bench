## ldbench: cook-ice: semi-join broadcast (cook-ice-membership) + fuse rank joins (cook-ice-rank-neighbors) vs upstream-7ac2725

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 35.22 s | baseline | 83.97 s | baseline | 7 | 0 | 0 | 0 |
| change-55f500b66cf71101b334b72e7ef670/default (485-SNAPSHOT) | `github:shohamyamin/trino@55f500b66cf71101b334b72e7ef670f56308a52e` | 34.91 s | -1.0% | 84.31 s | +0.3% | 7 | 0 | 0 | 0 |
| target2-366ecc480e5f58e14864d86514c1f3/default (485-SNAPSHOT) | `github:shohamyamin/trino@366ecc480e5f58e14864d86514c1f36a3eb6e884` | 34.32 s | -2.3% | 82.94 s | -1.3% | 7 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-membership` (`shohamyamin/trino@55f500b66cf`): 1 commit(s)
  1. Use semi-joins for broadcast joins with distinct build keys (`55f500b66cf`)
- **target2** `cook-ice-rank-neighbors` (`shohamyamin/trino@366ecc480e5`): 1 commit(s)
  1. Fuse adjacent rank joins over repeated grouped Iceberg queries (`366ecc480e5`)

No significant per-query timing changes.

_Results are derived from TPC-H and are not comparable to published TPC-H results._
