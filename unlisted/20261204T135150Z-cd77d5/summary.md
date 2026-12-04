## ldbench: Trino batch OPA: analyzer schema reuse and response handoff

Testing: Compare two independent ways to reduce coordinator work in batch OPA planning: reuse the table schema for column masks, or avoid a redundant OPA response executor handoff. All targets use the same batch OPA policy.

TPC-DS (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-d0010778abf23cbdb268132d9505fb/default (485-SNAPSHOT) | `github:trinodb/trino@d0010778abf23cbdb268132d9505fbf9524db67d` | 5.11 s | baseline | 3.72 s | baseline | 4 | 0 | 0 | 4 |
| change-993acebf2f5c18fc38eec867a39a22/default (485-SNAPSHOT) | `github:shohamyamin/trino@993acebf2f5c18fc38eec867a39a227089926944` | 5.18 s | -1.0% | 4.28 s | +13.3% | 4 | 0 | 0 | 4 |
| target2-c5e8cbdd5c37521cf40bc42adac882/default (485-SNAPSHOT) | `github:shohamyamin/trino@c5e8cbdd5c37521cf40bc42adac882508b17e430` | 5.15 s | +0.4% | 4.39 s | +24.6% | 4 | 0 | 0 | 4 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@d0010778abf`):

- **change** `shohamyamin/trino@993acebf2f5`: 1 commit(s)
  1. Reuse table column schemas when analyzing column masks (`993acebf2f5`)
- **target2** `shohamyamin/trino@c5e8cbdd5c3`: 1 commit(s)
  1. Avoid redundant executor handoffs for OPA responses (`c5e8cbdd5c3`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q33 | change-993acebf2f5c18fc38eec867a39a22/default | +7.6% [+1%, +18%] |  |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-d0010778abf23cbdb268132d9505fb/default | change-993acebf2f5c18fc38eec867a39a22/default | target2-c5e8cbdd5c37521cf40bc42adac882/default |
|---|---|---|---|
| q04 | 30 | 30 | 30 |
| q31 | 22 | 22 | 22 |
| q33 | 44 | 44 | 44 |
| q56 | 44 | 44 | 44 |

</details>

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
