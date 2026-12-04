## ldbench: Trino shared exchange: serializer sizing on TPC-DS

Testing: Screen adaptive uncompressed exchange output-buffer sizing on the three fragment-sharing target queries. Compare with the pinned fork commit rather than upstream.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 21.49 s | baseline | 55.76 s | baseline | 3 | 0 | 0 | 0 |
| change-ba18153e76e1375c2afaacd16b106a/default (485-SNAPSHOT) | `github:shohamyamin/trino@ba18153e76e1375c2afaacd16b106a5883e646c7` | 22.30 s | +1.6% | 59.40 s | +4.0% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@ba18153e76e`: 1 commit(s)
  1. Right-size uncompressed exchange page buffers (`ba18153e76e`)

No significant per-query timing changes.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q14 | change-ba18153e76e1375c2afaacd16b106a/default | +10.3% [+2%, +19%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
