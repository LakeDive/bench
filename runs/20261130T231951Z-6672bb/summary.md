## ldbench: Final PR check: correlated aggregate window + selective DF limits vs upstream-9416c94

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 62.90 s | baseline | 150.33 s | baseline | 22 | 0 | 0 | 0 |
| change-dbfc5d09a647279cea73eec19703d5/default (485-SNAPSHOT) | `github:shohamyamin/trino@dbfc5d09a647279cea73eec19703d5526f70edea` | 55.64 s | -9.1% | 131.03 s | -9.5% | 22 | 0 | 0 | 0 |
| target2-5535fa4e53bb0b6417bfb1df65f5d5/default (485-SNAPSHOT) | `github:shohamyamin/trino@5535fa4e53bb0b6417bfb1df65f5d54bc5b9f79e` | 60.04 s | -4.7% | 139.46 s | -8.2% | 22 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/correlated-aggregate-window` (`shohamyamin/trino@dbfc5d09a64`): 1 commit(s)
  1. Rewrite self aggregations to window functions (`dbfc5d09a64`)
- **target2** `pr/selective-dynamic-filter-limits` (`shohamyamin/trino@5535fa4e53b`): 1 commit(s)
  1. Raise dynamic filter limits for selective joins (`5535fa4e53b`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q17 | change-dbfc5d09a647279cea73eec19703d5/default | -86.2% [-87%, -86%] | yes |
| q05 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -26.2% [-28%, -23%] | yes |
| q07 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.1% [-17%, -9%] | yes |
| q09 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -12.9% [-15%, -10%] | yes |
| q10 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -12.2% [-15%, -9%] | yes |
| q20 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.4% [-13%, -4%] | yes |
| q06 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -7.3% [-14%, -3%] |  |
| q16 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -5.9% [-11%, -0%] | yes |
| q22 | change-dbfc5d09a647279cea73eec19703d5/default | -5.8% [-10%, -0%] |  |
| q21 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -5.8% [-7%, -4%] | yes |
| q04 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -5.1% [-10%, -0%] | yes |
| q14 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | +5.9% [+2%, +11%] | yes |
| q12 | change-dbfc5d09a647279cea73eec19703d5/default | +9.4% [+1%, +19%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q17 | change-dbfc5d09a647279cea73eec19703d5/default | -86.5% [-87%, -86%] | yes |
| q05 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -39.4% [-40%, -39%] | yes |
| q12 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -23.6% [-24%, -22%] | yes |
| q09 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -18.0% [-19%, -17%] | yes |
| q07 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -16.7% [-18%, -14%] | yes |
| q16 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -15.0% [-17%, -12%] | yes |
| q10 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.9% [-16%, -13%] | yes |
| q04 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -8.2% [-11%, -5%] | yes |
| q21 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -6.6% [-7%, -5%] | yes |
| q06 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -6.1% [-11%, -1%] |  |
| q06 | change-dbfc5d09a647279cea73eec19703d5/default | -5.9% [-11%, -2%] | yes |
| q22 | change-dbfc5d09a647279cea73eec19703d5/default | -5.5% [-7%, -2%] |  |
| q20 | target2-5535fa4e53bb0b6417bfb1df65f5d5/default | -5.5% [-13%, -2%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q17 | change-dbfc5d09a647279cea73eec19703d5/default | 717.9 MB | 466.8 MB | -35.0% | yes |

**Result sets differ between configurations:** q11

_Results are derived from TPC-H and are not comparable to published TPC-H results._
