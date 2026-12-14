## ldbench: engine-cook: tagged independent join layers on two workers

Testing: Distributed check after #64 for tagged broadcast grouping. Compare target answers, latency and memory plus a nonrecursive and a path guard.

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-distributed: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 2 worker(s), 4g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 79.23 s | baseline | 25.01 s | baseline | 5 | 0 | 0 | 0 |
| change-c93d2b83d2a60d45b7dd7b4e1fa66e/default (485-SNAPSHOT) | `github:shohamyamin/trino@c93d2b83d2a60d45b7dd7b4e1fa66eefda516d4c` | 78.20 s | +1.5% | 25.64 s | +9.6% | 5 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@c93d2b83d2a`: 1 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)

No significant per-query timing changes.

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
