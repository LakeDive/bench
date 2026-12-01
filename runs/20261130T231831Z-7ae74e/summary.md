## ldbench: Final PR check: GroupId pre-aggregation (pr/groupid-pre-aggregation) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 222.74 s | baseline | 595.32 s | baseline | 99 | 0 | 0 | 0 |
| change-de56081ac2a5c726ee15b789ef134e/default (485-SNAPSHOT) | `github:shohamyamin/trino@de56081ac2a5c726ee15b789ef134e7f406cfac5` | 209.80 s | -3.4% | 562.26 s | -3.3% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/groupid-pre-aggregation` (`shohamyamin/trino@de56081ac2a`): 2 commit(s)
  1. Add exchanges below GroupId aggregations (`ce70c71d79e`)
  1. Pre-aggregate rows below GroupId (`de56081ac2a`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q22 | change-de56081ac2a5c726ee15b789ef134e/default | -85.1% [-85%, -85%] | yes |
| q86 | change-de56081ac2a5c726ee15b789ef134e/default | -37.8% [-41%, -33%] | yes |
| q70 | change-de56081ac2a5c726ee15b789ef134e/default | -32.9% [-35%, -32%] | yes |
| q36 | change-de56081ac2a5c726ee15b789ef134e/default | -13.4% [-23%, -7%] | yes |
| q03 | change-de56081ac2a5c726ee15b789ef134e/default | -8.9% [-21%, -0%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q22 | change-de56081ac2a5c726ee15b789ef134e/default | -86.0% [-87%, -86%] | yes |
| q86 | change-de56081ac2a5c726ee15b789ef134e/default | -46.9% [-48%, -45%] | yes |
| q70 | change-de56081ac2a5c726ee15b789ef134e/default | -37.3% [-38%, -36%] | yes |
| q36 | change-de56081ac2a5c726ee15b789ef134e/default | -20.2% [-23%, -16%] | yes |
| q85 | change-de56081ac2a5c726ee15b789ef134e/default | -5.8% [-22%, -0%] |  |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
