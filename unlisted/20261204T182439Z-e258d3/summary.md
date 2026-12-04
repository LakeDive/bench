## ldbench: Trino Parquet: unpack nullable integer and long values in place

Testing: Compare nullable int/long decoding into unpublished output buffers against the pinned fork. Check the sampled temporary allocations separately from timed CPU, wall, planning, peak reservation and answer fingerprints.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 14.78 s | baseline | 37.89 s | baseline | 3 | 0 | 0 | 0 |
| change-93ff2e3b1fd3d3823331cef70d9601/default (485-SNAPSHOT) | `github:shohamyamin/trino@93ff2e3b1fd3d3823331cef70d9601338b7270b9` | 13.94 s | -6.1% | 36.13 s | -5.2% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@93ff2e3b1fd`: 1 commit(s)
  1. Expand nullable Parquet int and long values in place (`93ff2e3b1fd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q57 | change-93ff2e3b1fd3d3823331cef70d9601/default | -8.9% [-14%, -4%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q57 | change-93ff2e3b1fd3d3823331cef70d9601/default | -6.0% [-7%, -3%] |  |
| q47 | change-93ff2e3b1fd3d3823331cef70d9601/default | -5.9% [-9%, -5%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
