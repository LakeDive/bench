## ldbench: Trino shared fragment planning: check one representative consumer

Testing: Replace repeated pairwise partition compatibility checks with a check against the kept fragment's original parent; eliminate the consumer lists. Screen canonical many-consumer OPA plans for planning time, unchanged plans/answers, CPU and peak reservation.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.11 s | baseline | 11.26 s | baseline | 2 | 0 | 0 | 0 |
| change-1816294d1a255255d746353c57cbef/default (485-SNAPSHOT) | `github:shohamyamin/trino@1816294d1a255255d746353c57cbefb9c412ba67` | 8.05 s | -0.5% | 11.35 s | +0.6% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@1816294d1a2`: 1 commit(s)
  1. Check shared fragment consumers against the original parent (`1816294d1a2`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-1816294d1a255255d746353c57cbef/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
