## ldbench: cook-ice: merge replicated join layers (cook-ice-tagged-layers) TPC-DS SF10 regression check vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 16.43 s | baseline | 40.30 s | baseline | 10 | 0 | 0 | 0 |
| change-c93d2b83d2a60d45b7dd7b4e1fa66e/default (485-SNAPSHOT) | `github:shohamyamin/trino@c93d2b83d2a60d45b7dd7b4e1fa66eefda516d4c` | 16.64 s | -0.3% | 40.96 s | +2.0% | 10 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-tagged-layers` (`shohamyamin/trino@c93d2b83d2a`): 1 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
