## ldbench: Trino hash join: allocate position links only for duplicate build keys

Testing: Measure lazy duplicate-link allocation with distinct replicated entitlement keys on canonical OPA Logistics queries. Compare CPU, peak reservation, allocation stacks, elapsed and planning times, OPA calls and answers to the pinned baseline.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.01 s | baseline | 11.32 s | baseline | 2 | 0 | 0 | 0 |
| change-5e93bc51d6fa655a9fc03d2f68eb59/default (485-SNAPSHOT) | `github:shohamyamin/trino@5e93bc51d6fa655a9fc03d2f68eb59c6d3c32847` | 7.93 s | -2.4% | 11.07 s | -2.3% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@5e93bc51d6f`: 1 commit(s)
  1. Allocate hash join position links on the first duplicate (`5e93bc51d6f`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-5e93bc51d6fa655a9fc03d2f68eb59/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
