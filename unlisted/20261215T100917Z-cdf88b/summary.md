## ldbench: cook-ice: reuse build label tuples (cook-ice-factorized-star) full TPC-DS SF10 vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 191.99 s | baseline | 505.61 s | baseline | 99 | 0 | 0 | 0 |
| change-0ee92a5261f68ed23cdd95bc8a0e2f/default (485-SNAPSHOT) | `github:shohamyamin/trino@0ee92a5261f68ed23cdd95bc8a0e2f9630e6eb7f` | 183.22 s | -2.3% | 475.32 s | -2.0% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-factorized-star` (`shohamyamin/trino@0ee92a5261f`): 2 commit(s)
  1. Reuse build label tuples across grouped replicated joins (`0156b3d6164`)
  1. Admit tuple caches only for eligible intermediate aggregations (`0ee92a5261f`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -49.9% [-54%, -45%] |  |
| q57 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -32.9% [-39%, -23%] |  |
| q93 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -12.2% [-19%, -2%] |  |
| q51 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -9.9% [-14%, -6%] |  |
| q49 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -9.5% [-16%, -1%] |  |
| q46 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -9.4% [-18%, -1%] |  |
| q56 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -8.2% [-16%, -1%] |  |
| q07 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -7.8% [-13%, -2%] |  |
| q97 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -7.6% [-13%, -1%] |  |
| q89 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -7.3% [-15%, -0%] |  |
| q62 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +9.5% [+0%, +21%] |  |
| q25 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +14.0% [+3%, +24%] |  |
| q35 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +15.8% [+1%, +24%] |  |
| q24 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +17.3% [+7%, +22%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -54.7% [-58%, -49%] |  |
| q57 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -37.1% [-42%, -30%] |  |
| q93 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -15.4% [-18%, -10%] |  |
| q89 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -11.6% [-14%, -8%] |  |
| q51 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -9.7% [-13%, -6%] |  |
| q97 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -7.5% [-13%, -2%] |  |
| q62 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +7.3% [+3%, +16%] |  |
| q24 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | +8.2% [+0%, +10%] |  |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
