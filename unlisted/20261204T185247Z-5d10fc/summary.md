## ldbench: Trino nullable Parquet decode: OPA entitlement workload screen

Testing: The SF10 TPC-DS screen reduced CPU on q47 and q57. Measure the same unmodified Parquet reader SHA on the remaining canonical OPA targets, checking CPU, planning, wall, peak reservation, policy calls and answers.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 11.24 s | baseline | 15.27 s | baseline | 2 | 0 | 0 | 0 |
| change-93ff2e3b1fd3d3823331cef70d9601/default (485-SNAPSHOT) | `github:shohamyamin/trino@93ff2e3b1fd3d3823331cef70d9601338b7270b9` | 11.16 s | -0.8% | 15.54 s | +1.7% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@93ff2e3b1fd`: 1 commit(s)
  1. Expand nullable Parquet int and long values in place (`93ff2e3b1fd`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-93ff2e3b1fd3d3823331cef70d9601/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
