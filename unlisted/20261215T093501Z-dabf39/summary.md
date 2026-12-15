## ldbench: cook-ice: factor grouping tuples (cook-ice-factorized-keys) + compact distinct states (cook-ice-lane-state) vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 23.93 s | baseline | 59.56 s | baseline | 10 | 0 | 0 | 0 |
| change-0f22c800b5d5bc9a670119f621ef96/default (485-SNAPSHOT) | `github:shohamyamin/trino@0f22c800b5d5bc9a670119f621ef96475c08ffbe` | 23.32 s | -1.0% | 58.38 s | +0.4% | 10 | 0 | 0 | 0 |
| target2-66534763fae0ac0f4a1f3f21c9e2cf/default (485-SNAPSHOT) | `github:shohamyamin/trino@66534763fae0ac0f4a1f3f21c9e2cf1a5039a0d1` | 23.34 s | -4.2% | 58.13 s | -5.3% | 10 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-factorized-keys` (`shohamyamin/trino@0f22c800b5d`): 1 commit(s)
  1. Factor repeated grouping tuples across dates in final aggregation (`0f22c800b5d`)
- **target2** `cook-ice-lane-state` (`shohamyamin/trino@66534763fae`): 1 commit(s)
  1. Compact ordinary aggregate states in mixed distinct plans (`66534763fae`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q95 | target2-66534763fae0ac0f4a1f3f21c9e2cf/default | -8.1% [-17%, -0%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q42 | target2-66534763fae0ac0f4a1f3f21c9e2cf/default | -14.2% [-16%, -1%] |  |
| q03 | change-0f22c800b5d5bc9a670119f621ef96/default | +18.6% [+3%, +28%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
