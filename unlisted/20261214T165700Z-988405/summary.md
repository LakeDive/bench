## ldbench: engine-cook: confirm independent step traversal across hierarchy

Testing: Full single-node regression check following #77. Primary wall q02 and q05; compare ordered keys and full multiplicities within SQL ties on q02. Check all other queries, peak reservations, internal exchange and failure parity.

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 118.88 s | baseline | 47.40 s | baseline | 20 | 0 | 0 | 0 |
| change-db766d17e8e9dce7a038e7c6032f2e/default (485-SNAPSHOT) | `github:shohamyamin/trino@db766d17e8e9dce7a038e7c6032f2eed853b0c2f` | 117.49 s | -4.1% | 46.74 s | -2.4% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@db766d17e8e`: 3 commit(s)
  1. Index independent inputs for recursive parent joins (`c95aafc584e`)
  1. Guard recursive step indexes against memory pressure (`a60c0bcd1d0`)
  1. Bound recursive index capacity per level (`db766d17e8e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q05 | change-db766d17e8e9dce7a038e7c6032f2e/default | -50.0% [-55%, -47%] | yes |
| q02 | change-db766d17e8e9dce7a038e7c6032f2e/default | -46.9% [-52%, -41%] | yes |
| q13 | change-db766d17e8e9dce7a038e7c6032f2e/default | +7.0% [+0%, +13%] |  |
| q04 | change-db766d17e8e9dce7a038e7c6032f2e/default | +13.9% [+2%, +31%] |  |
| q03 | change-db766d17e8e9dce7a038e7c6032f2e/default | +17.0% [+3%, +26%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q05 | change-db766d17e8e9dce7a038e7c6032f2e/default | -38.5% [-45%, -29%] | yes |
| q09 | change-db766d17e8e9dce7a038e7c6032f2e/default | -6.2% [-15%, -0%] |  |
| q03 | change-db766d17e8e9dce7a038e7c6032f2e/default | +14.0% [+0%, +33%] |  |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
