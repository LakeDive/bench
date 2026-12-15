## ldbench: cook-ice: index recursive traversals (cook-ice-recursive-index) TPC-DS SF10 regression check vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 25.55 s | baseline | 63.10 s | baseline | 10 | 0 | 0 | 0 |
| change-1ea7c969981debb8eb22b7c979c7bc/default (485-SNAPSHOT) | `github:shohamyamin/trino@1ea7c969981debb8eb22b7c979c7bcc3b9972d8d` | 25.57 s | +0.6% | 64.25 s | -0.3% | 10 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-recursive-index` (`shohamyamin/trino@1ea7c969981`): 1 commit(s)
  1. Index bounded recursive traversals over Iceberg snapshots (`1ea7c969981`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
