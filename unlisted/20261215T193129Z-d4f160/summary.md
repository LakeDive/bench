## ldbench: cook-ice: factorized-star q62 + noise check (cook-ice-factorized-star) THOROUGH TPC-DS SF10 vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 19.76 s | baseline | 52.93 s | baseline | 6 | 0 | 0 | 0 |
| change-0ee92a5261f68ed23cdd95bc8a0e2f/default (485-SNAPSHOT) | `github:shohamyamin/trino@0ee92a5261f68ed23cdd95bc8a0e2f9630e6eb7f` | 15.90 s | -12.2% | 38.82 s | -12.6% | 6 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-factorized-star` (`shohamyamin/trino@0ee92a5261f`): 2 commit(s)
  1. Reuse build label tuples across grouped replicated joins (`0156b3d6164`)
  1. Admit tuple caches only for eligible intermediate aggregations (`0ee92a5261f`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -29.0% [-31%, -27%] |  |
| q57 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -24.1% [-26%, -23%] |  |
| q25 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -5.5% [-9%, -0%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -34.9% [-36%, -34%] |  |
| q57 | change-0ee92a5261f68ed23cdd95bc8a0e2f/default | -28.5% [-30%, -28%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
