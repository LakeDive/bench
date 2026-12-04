## ldbench: Trino nullable reader and dense probe reuse: combined TPC-DS screen

Testing: Measure the two changes together against the pinned fork, with the reader-only candidate in the same run to isolate the incremental join effect. Screen the three TPC-DS targets plus quick guards; do not infer combined savings from separate runs.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x INTEL(R) XEON(R) PLATINUM 8573C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 32.52 s | baseline | 77.35 s | baseline | 12 | 0 | 0 | 0 |
| change-bc86d060a6362f04cce10351b1752f/default (485-SNAPSHOT) | `github:shohamyamin/trino@bc86d060a6362f04cce10351b1752f9ad5de636b` | 32.01 s | -3.8% | 75.61 s | -3.1% | 12 | 0 | 0 | 0 |
| target2-93ff2e3b1fd3d3823331cef70d9601/default (485-SNAPSHOT) | `github:shohamyamin/trino@93ff2e3b1fd3d3823331cef70d9601338b7270b9` | 31.67 s | -5.7% | 75.67 s | -7.7% | 12 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@bc86d060a63`: 2 commit(s)
  1. Expand nullable Parquet int and long values in place (`93ff2e3b1fd`)
  1. Reuse dense probe hash buffer for join positions (`bc86d060a63`)
- **target2** `shohamyamin/trino@93ff2e3b1fd`: 1 commit(s)
  1. Expand nullable Parquet int and long values in place (`93ff2e3b1fd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q27 | change-bc86d060a6362f04cce10351b1752f/default | -24.8% [-53%, -15%] |  |
| q27 | target2-93ff2e3b1fd3d3823331cef70d9601/default | -16.7% [-50%, -8%] |  |
| q19 | target2-93ff2e3b1fd3d3823331cef70d9601/default | -14.8% [-25%, -2%] |  |
| q36 | change-bc86d060a6362f04cce10351b1752f/default | +8.7% [+5%, +21%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q19 | target2-93ff2e3b1fd3d3823331cef70d9601/default | -14.1% [-17%, -6%] |  |
| q98 | target2-93ff2e3b1fd3d3823331cef70d9601/default | -10.7% [-18%, -1%] |  |
| q98 | change-bc86d060a6362f04cce10351b1752f/default | -10.1% [-16%, -1%] |  |
| q55 | change-bc86d060a6362f04cce10351b1752f/default | -9.5% [-15%, -5%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
