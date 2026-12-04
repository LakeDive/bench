## ldbench: Calibrate batch OPA overhead on pinned Trino at SF10

Testing: Baseline-only diagnostic: use the canonical access-control comparison on one unchanged upstream commit to estimate the wall and analysis time attributable to batch OPA on the target queries at SF10. This is not a candidate or a speedup claim.

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-d0010778abf23cbdb268132d9505fb/no-access-control (485-SNAPSHOT) | `github:trinodb/trino@d0010778abf23cbdb268132d9505fbf9524db67d` | 16.69 s | baseline | 35.42 s | baseline | 4 | 0 | 0 | 0 |
| baseline-d0010778abf23cbdb268132d9505fb/opa (485-SNAPSHOT) | `github:trinodb/trino@d0010778abf23cbdb268132d9505fbf9524db67d` | 16.88 s | +1.7% | 34.91 s | -2.3% | 4 | 0 | 0 | 0 |
| baseline-d0010778abf23cbdb268132d9505fb/opa-batched (485-SNAPSHOT) | `github:trinodb/trino@d0010778abf23cbdb268132d9505fbf9524db67d` | 17.55 s | +6.3% | 36.45 s | +3.9% | 4 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@d0010778abf`):


No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-d0010778abf23cbdb268132d9505fb/opa | baseline-d0010778abf23cbdb268132d9505fb/opa-batched |
|---|---|---|
| q04 | 268 | 30 |
| q31 | 167 | 22 |
| q33 | 405 | 44 |
| q56 | 405 | 44 |

</details>

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
