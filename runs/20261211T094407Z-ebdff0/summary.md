## ldbench: Final PR check: GroupId pre-aggregation, changed plans (pr/groupid-pre-aggregation) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 35.36 s | baseline | 93.73 s | baseline | 9 | 0 | 0 | 0 |
| change-de56081ac2a5c726ee15b789ef134e/default (485-SNAPSHOT) | `github:shohamyamin/trino@de56081ac2a5c726ee15b789ef134e7f406cfac5` | 23.36 s | -29.2% | 60.32 s | -33.3% | 9 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/groupid-pre-aggregation` (`shohamyamin/trino@de56081ac2a`): 2 commit(s)
  1. Add exchanges below GroupId aggregations (`ce70c71d79e`)
  1. Pre-aggregate rows below GroupId (`de56081ac2a`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q22 | change-de56081ac2a5c726ee15b789ef134e/default | -85.6% [-87%, -85%] | yes |
| q86 | change-de56081ac2a5c726ee15b789ef134e/default | -35.6% [-41%, -30%] | yes |
| q70 | change-de56081ac2a5c726ee15b789ef134e/default | -32.5% [-36%, -27%] | yes |
| q36 | change-de56081ac2a5c726ee15b789ef134e/default | -12.8% [-17%, -9%] | yes |
| q14 | change-de56081ac2a5c726ee15b789ef134e/default | -8.3% [-12%, -0%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q22 | change-de56081ac2a5c726ee15b789ef134e/default | -87.5% [-88%, -87%] | yes |
| q86 | change-de56081ac2a5c726ee15b789ef134e/default | -49.7% [-51%, -47%] | yes |
| q70 | change-de56081ac2a5c726ee15b789ef134e/default | -41.5% [-43%, -38%] | yes |
| q36 | change-de56081ac2a5c726ee15b789ef134e/default | -15.8% [-20%, -14%] | yes |
| q14 | change-de56081ac2a5c726ee15b789ef134e/default | -9.1% [-14%, -2%] | yes |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
