## ldbench: Final PR check: REST view lookup (pr/iceberg-rest-view-lookup) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 220.99 s | baseline | 590.79 s | baseline | 99 | 0 | 0 | 0 |
| change-52c33b767c01fa0304bca5b3aa8dbe/default (485-SNAPSHOT) | `github:shohamyamin/trino@52c33b767c01fa0304bca5b3aa8dbedcfbe89467` | 220.44 s | -0.1% | 590.07 s | +0.0% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/iceberg-rest-view-lookup` (`shohamyamin/trino@52c33b767c0`): 1 commit(s)
  1. Skip REST view lookup for names that are tables (`52c33b767c0`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q34 | change-52c33b767c01fa0304bca5b3aa8dbe/default | -15.2% [-25%, -4%] |  |
| q25 | change-52c33b767c01fa0304bca5b3aa8dbe/default | -9.8% [-15%, -2%] |  |
| q33 | change-52c33b767c01fa0304bca5b3aa8dbe/default | -8.6% [-16%, -0%] |  |
| q35 | change-52c33b767c01fa0304bca5b3aa8dbe/default | -8.5% [-11%, -5%] |  |
| q46 | change-52c33b767c01fa0304bca5b3aa8dbe/default | -7.2% [-10%, -1%] |  |
| q69 | change-52c33b767c01fa0304bca5b3aa8dbe/default | +11.7% [+2%, +18%] |  |

**Result sets differ between configurations:** q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
