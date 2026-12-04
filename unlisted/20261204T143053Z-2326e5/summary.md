## ldbench: Trino shared fragments: bounded scheduler traversal

Testing: Stop expanding a stage tree once a shared fragment is detected and switch to the existing graph ordering. Check recursive plans and distributed execution with the same stage order.

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-distributed: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 2 worker(s), 4g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 42.28 s | baseline | 14.58 s | baseline | 7 | 0 | 0 | 0 |
| change-d8fd71e7137b4e56c67e75504b5d18/default (485-SNAPSHOT) | `github:shohamyamin/trino@d8fd71e7137b4e56c67e75504b5d18f41ed1e555` | 42.55 s | +0.8% | 14.51 s | +0.9% | 7 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@d8fd71e7137`: 1 commit(s)
  1. Bound traversal when scheduling shared fragments (`d8fd71e7137`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q10 | change-d8fd71e7137b4e56c67e75504b5d18/default | +9.2% [+6%, +15%] |  |

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
