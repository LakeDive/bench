## ldbench: Trino dense join probes: reuse page hash array for results

Testing: Measure reuse of the dense non-RLE hash buffer as the join position cache on OPA entitlement queries. Sparse probes keep separate arrays. Compare CPU, peak reservation, allocation stacks, answers and OPA calls.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.38 s | baseline | 11.48 s | baseline | 2 | 0 | 0 | 0 |
| change-7980381dfaaef0378ae4c4ee326411/default (485-SNAPSHOT) | `github:shohamyamin/trino@7980381dfaaef0378ae4c4ee3264119039ab9ceb` | 8.28 s | +0.1% | 11.02 s | -2.7% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@7980381dfaa`: 1 commit(s)
  1. Reuse dense probe hash buffer for join positions (`7980381dfaa`)

No significant per-query timing changes.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| j15_exists | change-7980381dfaaef0378ae4c4ee326411/default | -6.6% [-9%, -6%] |  |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-7980381dfaaef0378ae4c4ee326411/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
