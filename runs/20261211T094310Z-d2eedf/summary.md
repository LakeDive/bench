## ldbench: Final PR check: selective DF limits, TPC-H (pr/selective-dynamic-filter-limits) vs upstream-9416c94

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 57.42 s | baseline | 142.54 s | baseline | 22 | 0 | 0 | 0 |
| change-5535fa4e53bb0b6417bfb1df65f5d5/default (485-SNAPSHOT) | `github:shohamyamin/trino@5535fa4e53bb0b6417bfb1df65f5d54bc5b9f79e` | 55.54 s | -3.4% | 135.39 s | -5.9% | 22 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/selective-dynamic-filter-limits` (`shohamyamin/trino@5535fa4e53b`): 1 commit(s)
  1. Raise dynamic filter limits for selective joins (`5535fa4e53b`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q05 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -24.6% [-27%, -21%] | yes |
| q12 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.0% [-18%, -7%] | yes |
| q09 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.9% [-17%, -9%] | yes |
| q10 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.0% [-15%, -5%] | yes |
| q20 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -7.6% [-12%, -2%] | yes |
| q07 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -7.0% [-11%, -4%] | yes |
| q03 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -5.2% [-8%, -1%] | yes |
| q15 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | +11.4% [+2%, +14%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q05 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -36.1% [-38%, -34%] | yes |
| q12 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -23.5% [-25%, -21%] | yes |
| q09 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -17.5% [-21%, -15%] | yes |
| q07 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.8% [-16%, -12%] | yes |
| q10 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.8% [-15%, -12%] | yes |
| q16 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.9% [-13%, -10%] | yes |

**Result sets differ between configurations:** q11

_Results are derived from TPC-H and are not comparable to published TPC-H results._
