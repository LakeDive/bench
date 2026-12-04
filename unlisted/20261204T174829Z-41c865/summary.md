## ldbench: Trino lookup joins: batch result reuse, OPA SF10

Testing: Replacement for #26 which never started due to occupied runner slots. Compare batch hash lookup array reuse against the pinned fork on canonical OPA entitlement filters; measure CPU, allocation, peak reservation and answer parity.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 9.09 s | baseline | 12.74 s | baseline | 2 | 0 | 0 | 0 |
| change-e44a8988e7f18338b13f3afeb23e93/default (485-SNAPSHOT) | `github:shohamyamin/trino@e44a8988e7f18338b13f3afeb23e9365c8d6919e` | 8.74 s | -4.6% | 12.25 s | -4.0% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@e44a8988e7f`: 1 commit(s)
  1. Reuse first-bucket candidates as batch lookup results (`e44a8988e7f`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-e44a8988e7f18338b13f3afeb23e93/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
