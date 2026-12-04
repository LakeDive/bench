## ldbench: Trino grouped decimal SUM: reuse intermediate serialization scratch

Testing: Measure per-grouped-state scratch reuse for decimal SUM intermediate serialization independently of the Parquet candidate. Compare timed CPU, wall, planning, peak reservation and answer fingerprints; profile allocation on q14,q47,q57.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 14.93 s | baseline | 37.48 s | baseline | 3 | 0 | 0 | 0 |
| change-2a11ad9a4c0ca2116d12a2de390d9d/default (485-SNAPSHOT) | `github:shohamyamin/trino@2a11ad9a4c0ca2116d12a2de390d9d69bdd47153` | 14.78 s | -5.0% | 38.69 s | +1.3% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@2a11ad9a4c0`: 1 commit(s)
  1. Reuse grouped decimal sum serialization buffer (`2a11ad9a4c0`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q57 | change-2a11ad9a4c0ca2116d12a2de390d9d/default | -9.9% [-12%, -2%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
