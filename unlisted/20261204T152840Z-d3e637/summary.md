## ldbench: Trino shared exchange: size serializer buffers from recent pages

Testing: Compare adaptive output-buffer sizing for uncompressed, unencrypted exchange pages against the pinned fork baseline. Profile allocation during the canonical OPA entitlement queries as well as measuring CPU, wall and peak memory.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.55 s | baseline | 11.93 s | baseline | 2 | 0 | 0 | 0 |
| change-ba18153e76e1375c2afaacd16b106a/default (485-SNAPSHOT) | `github:shohamyamin/trino@ba18153e76e1375c2afaacd16b106a5883e646c7` | 8.72 s | +1.8% | 12.26 s | +3.5% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@ba18153e76e`: 1 commit(s)
  1. Right-size uncompressed exchange page buffers (`ba18153e76e`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-ba18153e76e1375c2afaacd16b106a/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
