## ldbench: cook-ice: recursive-index q02 isolation check (cook-ice-recursive-index) THOROUGH hierarchy SF1 q02,q12 vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 22.65 s | baseline | 8.81 s | baseline | 2 | 0 | 0 | 0 |
| change-7109566bdff752cf5d94b9d555364c/default (485-SNAPSHOT) | `github:shohamyamin/trino@7109566bdff752cf5d94b9d555364c7d639c5367` | 22.41 s | -1.1% | 8.84 s | +0.2% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-recursive-index` (`shohamyamin/trino@7109566bdff`): 2 commit(s)
  1. Index bounded recursive traversals over Iceberg snapshots (`1ea7c969981`)
  1. Keep upstream plan for unmatched recursive CTEs (`7109566bdff`)

No significant per-query timing changes.

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
