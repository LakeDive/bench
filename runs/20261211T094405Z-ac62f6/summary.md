## ldbench: Final PR check: vectorized LIKE (pr/like-simd-substring) vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 42.64 s | baseline | 104.92 s | baseline | 43 | 0 | 0 | 0 |
| change-4c7bf452f938b8f3cef1364ba2b23e/default (485-SNAPSHOT) | `github:shohamyamin/trino@4c7bf452f938b8f3cef1364ba2b23e2252645db7` | 42.74 s | -1.2% | 103.52 s | -1.3% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/like-simd-substring` (`shohamyamin/trino@4c7bf452f93`): 1 commit(s)
  1. Vectorize LIKE literal substring search (`4c7bf452f93`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q20 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -19.1% [-24%, -17%] |  |
| q23 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -7.9% [-12%, -1%] |  |
| q33 | change-4c7bf452f938b8f3cef1364ba2b23e/default | +6.7% [+1%, +10%] |  |
| q07 | change-4c7bf452f938b8f3cef1364ba2b23e/default | +18.2% [+8%, +23%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q20 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -31.7% [-32%, -31%] |  |
| q23 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -12.7% [-14%, -12%] |  |
| q21 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -5.6% [-6%, -5%] |  |
| q22 | change-4c7bf452f938b8f3cef1364ba2b23e/default | -5.6% [-6%, -5%] |  |
| q02 | change-4c7bf452f938b8f3cef1364ba2b23e/default | +8.3% [+0%, +19%] |  |

**Result sets differ between configurations:** q03, q17, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
