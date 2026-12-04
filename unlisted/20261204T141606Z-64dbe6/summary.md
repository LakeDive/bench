## ldbench: Trino shared fragments: Logistics entitlement-table row filters

Testing: Compare compact per-consumer queues and planner comparison changes with the existing fragment-sharing fork commit, under the canonical OPA EXISTS policy on access_manifest.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.37 s | baseline | 11.37 s | baseline | 2 | 0 | 0 | 0 |
| change-4e61194b1b9dfe7c065eaed3c3d3f0/default (485-SNAPSHOT) | `github:shohamyamin/trino@4e61194b1b9dfe7c065eaed3c3d3f091422e31dc` | 8.69 s | +3.1% | 11.84 s | +3.6% | 2 | 0 | 0 | 0 |
| target2-a6e06c556b5ddd8372e3140b211c00/default (485-SNAPSHOT) | `github:shohamyamin/trino@a6e06c556b5ddd8372e3140b211c0025ef20e5dc` | 8.04 s | -2.7% | 11.28 s | +0.2% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@4e61194b1b9`: 1 commit(s)
  1. Reduce allocations in exchange client queues (`4e61194b1b9`)
- **target2** `shohamyamin/trino@a6e06c556b5`: 1 commit(s)
  1. Streamline common fragment node matching (`a6e06c556b5`)

No significant per-query timing changes.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| j15_exists | change-4e61194b1b9dfe7c065eaed3c3d3f0/default | +5.2% [+2%, +6%] |  |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-4e61194b1b9dfe7c065eaed3c3d3f0/default | target2-a6e06c556b5ddd8372e3140b211c00/default |
|---|---|---|---|
| j05_exists | 98 | 98 | 98 |
| j15_exists | 278 | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
