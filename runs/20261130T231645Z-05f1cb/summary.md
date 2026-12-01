## ldbench: Final PR check: selective DF limits (pr/selective-dynamic-filter-limits) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 212.83 s | baseline | 571.79 s | baseline | 99 | 0 | 0 | 0 |
| change-5535fa4e53bb0b6417bfb1df65f5d5/default (485-SNAPSHOT) | `github:shohamyamin/trino@5535fa4e53bb0b6417bfb1df65f5d54bc5b9f79e` | 205.47 s | -4.2% | 539.80 s | -7.3% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/selective-dynamic-filter-limits` (`shohamyamin/trino@5535fa4e53b`): 1 commit(s)
  1. Raise dynamic filter limits for selective joins (`5535fa4e53b`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q26 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -17.0% [-23%, -5%] | yes |
| q18 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -15.7% [-23%, -9%] | yes |
| q27 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.9% [-20%, -4%] | yes |
| q28 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.6% [-19%, -10%] | yes |
| q29 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.2% [-23%, -8%] | yes |
| q35 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -14.1% [-23%, -4%] | yes |
| q16 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.7% [-19%, -1%] | yes |
| q69 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.2% [-28%, -2%] | yes |
| q38 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.8% [-16%, -2%] | yes |
| q31 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.7% [-19%, -1%] | yes |
| q44 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.2% [-14%, -2%] | yes |
| q23 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.1% [-11%, -7%] | yes |
| q10 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -9.1% [-21%, -2%] | yes |
| q98 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -8.1% [-15%, -0%] | yes |
| q25 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -8.1% [-16%, -1%] | yes |

22 significant changes in total (20 faster, 2 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q18 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -27.3% [-33%, -22%] | yes |
| q10 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -20.4% [-38%, -1%] | yes |
| q92 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -17.6% [-35%, -1%] | yes |
| q35 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -16.2% [-31%, -2%] | yes |
| q80 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -15.4% [-22%, -1%] | yes |
| q69 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -15.0% [-43%, -5%] | yes |
| q29 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.6% [-29%, -6%] | yes |
| q55 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -13.2% [-33%, -1%] | yes |
| q28 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -12.8% [-23%, -2%] | yes |
| q45 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -12.5% [-22%, -5%] | yes |
| q31 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -12.1% [-27%, -1%] | yes |
| q26 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.8% [-23%, -5%] | yes |
| q01 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.8% [-30%, -2%] | yes |
| q38 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.6% [-20%, -4%] | yes |
| q88 | change-5535fa4e53bb0b6417bfb1df65f5d5/default | -11.2% [-22%, -1%] | yes |

25 significant CPU time changes in total; the 15 largest are listed.

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
