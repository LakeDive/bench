## ldbench: Trino local exchange: Logistics entitlement hash partitions

Testing: Measure direct partition assignment from batched hashes in local exchanges feeding the canonical OPA entitlement-table workload. Identical fork baseline to the previous allocation screen.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.88 s | baseline | 12.36 s | baseline | 2 | 0 | 0 | 0 |
| change-5679fe2950bc5ec49c84496f184f2a/default (485-SNAPSHOT) | `github:shohamyamin/trino@5679fe2950bc5ec49c84496f184f2ab40457ea1f` | 9.20 s | +5.4% | 13.17 s | +9.1% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@5679fe2950b`: 1 commit(s)
  1. Assign local hash partitions directly (`5679fe2950b`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-5679fe2950bc5ec49c84496f184f2a/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
