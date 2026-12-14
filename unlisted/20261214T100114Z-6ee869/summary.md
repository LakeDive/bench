## ldbench: engine-cook: replicated membership retry after upstream dependency throttling

Testing: Retry of #61 after a Maven Central 429 during preparation of the baseline. Same replicated filtering join change and OPA configuration.

Logistics access control (ldbench) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x INTEL(R) XEON(R) PLATINUM 8573C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 5.27 s | baseline | 4.45 s | baseline | 3 | 0 | 0 | 0 |
| change-55f500b66cf71101b334b72e7ef670/default (485-SNAPSHOT) | `github:shohamyamin/trino@55f500b66cf71101b334b72e7ef670f56308a52e` | 4.87 s | -5.1% | 4.25 s | -1.5% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@55f500b66cf`: 1 commit(s)
  1. Use semi-joins for broadcast joins with distinct build keys (`55f500b66cf`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default | change-55f500b66cf71101b334b72e7ef670/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |
| j05_in | 98 | 98 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
