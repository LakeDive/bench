## ldbench: Trino flat hash aggregation: reuse group ID on probe hits

Testing: Measure whether returning the group ID already loaded during equality checking saves CPU on aggregation-heavy queries. Compare answers, CPU, peak reservation and plans against the pinned fork baseline.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 22.75 s | baseline | 56.95 s | baseline | 3 | 0 | 0 | 0 |
| change-d97e980b30ea7b6950cf5d8847d1f5/default (485-SNAPSHOT) | `github:shohamyamin/trino@d97e980b30ea7b6950cf5d8847d1f59c7776f2a8` | 21.78 s | -3.2% | 53.88 s | -2.2% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@d97e980b30e`: 1 commit(s)
  1. Return the matched group ID directly from flat hash probes (`d97e980b30e`)

No significant per-query timing changes.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q14 | change-d97e980b30ea7b6950cf5d8847d1f5/default | -8.8% [-18%, -5%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
