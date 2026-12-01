## ldbench: Final PR check: flat hash varchar hash + LIKE SIMD vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 32.69 s | baseline | 82.03 s | baseline | 43 | 0 | 0 | 0 |
| change-a5a6971755d7616ea3c07634bd5e0d/default (485-SNAPSHOT) | `github:shohamyamin/trino@a5a6971755d7616ea3c07634bd5e0de3fced0bdb` | 31.89 s | -1.5% | 79.91 s | -2.4% | 43 | 0 | 0 | 0 |
| target2-4c7bf452f938b8f3cef1364ba2b23e/default (485-SNAPSHOT) | `github:shohamyamin/trino@4c7bf452f938b8f3cef1364ba2b23e2252645db7` | 32.69 s | +0.2% | 81.90 s | +0.0% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/flathash-cache-varchar-hash` (`shohamyamin/trino@a5a6971755d`): 1 commit(s)
  1. Cache hash values for variable width group keys (`a5a6971755d`)
- **target2** `pr/like-simd-substring` (`shohamyamin/trino@4c7bf452f93`): 1 commit(s)
  1. Vectorize LIKE literal substring search (`4c7bf452f93`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q20 | target2-4c7bf452f938b8f3cef1364ba2b23e/default | -15.4% [-19%, -14%] |  |
| q13 | change-a5a6971755d7616ea3c07634bd5e0d/default | -15.1% [-19%, -11%] |  |
| q17 | change-a5a6971755d7616ea3c07634bd5e0d/default | -14.2% [-19%, -9%] |  |
| q16 | change-a5a6971755d7616ea3c07634bd5e0d/default | -13.6% [-17%, -10%] |  |
| q33 | change-a5a6971755d7616ea3c07634bd5e0d/default | -12.4% [-17%, -8%] |  |
| q34 | change-a5a6971755d7616ea3c07634bd5e0d/default | -11.8% [-17%, -8%] |  |
| q14 | change-a5a6971755d7616ea3c07634bd5e0d/default | -9.5% [-15%, -5%] |  |
| q12 | change-a5a6971755d7616ea3c07634bd5e0d/default | -8.1% [-14%, -4%] |  |
| q29 | target2-4c7bf452f938b8f3cef1364ba2b23e/default | +5.7% [+4%, +9%] |  |
| q29 | change-a5a6971755d7616ea3c07634bd5e0d/default | +9.7% [+8%, +14%] |  |
| q19 | change-a5a6971755d7616ea3c07634bd5e0d/default | +16.6% [+6%, +29%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q20 | target2-4c7bf452f938b8f3cef1364ba2b23e/default | -21.2% [-22%, -20%] |  |
| q13 | change-a5a6971755d7616ea3c07634bd5e0d/default | -19.4% [-21%, -18%] |  |
| q14 | change-a5a6971755d7616ea3c07634bd5e0d/default | -14.8% [-16%, -13%] |  |
| q17 | change-a5a6971755d7616ea3c07634bd5e0d/default | -14.7% [-17%, -11%] |  |
| q16 | change-a5a6971755d7616ea3c07634bd5e0d/default | -13.3% [-15%, -10%] |  |
| q12 | change-a5a6971755d7616ea3c07634bd5e0d/default | -12.7% [-15%, -11%] |  |
| q33 | change-a5a6971755d7616ea3c07634bd5e0d/default | -12.0% [-15%, -9%] |  |
| q34 | change-a5a6971755d7616ea3c07634bd5e0d/default | -11.2% [-15%, -8%] |  |
| q05 | change-a5a6971755d7616ea3c07634bd5e0d/default | -10.3% [-12%, -8%] |  |
| q23 | target2-4c7bf452f938b8f3cef1364ba2b23e/default | -7.9% [-9%, -7%] |  |
| q36 | change-a5a6971755d7616ea3c07634bd5e0d/default | -5.6% [-7%, -3%] |  |
| q29 | target2-4c7bf452f938b8f3cef1364ba2b23e/default | +8.0% [+6%, +10%] |  |
| q29 | change-a5a6971755d7616ea3c07634bd5e0d/default | +13.7% [+12%, +15%] |  |

**Result sets differ between configurations:** q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
