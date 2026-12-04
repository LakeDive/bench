## ldbench: Trino nullable reader and dense probe reuse: combined OPA screen

Testing: Measure the combined candidate with the probe-only branch as a same-run comparator. Check timed CPU and peak memory, answer fingerprints and policy-call counts on the canonical OPA entitlement queries.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 10.91 s | baseline | 15.08 s | baseline | 2 | 0 | 0 | 0 |
| change-bc86d060a6362f04cce10351b1752f/default (485-SNAPSHOT) | `github:shohamyamin/trino@bc86d060a6362f04cce10351b1752f9ad5de636b` | 10.91 s | -0.4% | 14.44 s | -3.9% | 2 | 0 | 0 | 0 |
| target2-7980381dfaaef0378ae4c4ee326411/default (485-SNAPSHOT) | `github:shohamyamin/trino@7980381dfaaef0378ae4c4ee3264119039ab9ceb` | 10.63 s | -2.5% | 14.69 s | -2.8% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@bc86d060a63`: 2 commit(s)
  1. Expand nullable Parquet int and long values in place (`93ff2e3b1fd`)
  1. Reuse dense probe hash buffer for join positions (`bc86d060a63`)
- **target2** `shohamyamin/trino@7980381dfaa`: 1 commit(s)
  1. Reuse dense probe hash buffer for join positions (`7980381dfaa`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-bc86d060a6362f04cce10351b1752f/default | target2-7980381dfaaef0378ae4c4ee326411/default |
|---|---|---|---|
| j05_exists | 98 | 98 | 98 |
| j15_exists | 278 | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
