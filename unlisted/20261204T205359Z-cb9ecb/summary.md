## ldbench: Trino PagesIndex sort: avoid unnecessary pivot comparisons

Testing: Measure short-circuit median pivot selection on sorting and ranking workloads against the pinned fork. Check CPU, wall, result fingerprints, planning and peak reservation. Sampled pivot cost was small; this is a quick screen, not an expected 10% saving.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 18.79 s | baseline | 46.99 s | baseline | 4 | 0 | 0 | 0 |
| change-dd149db290d2e9257bab05da729a5a/default (485-SNAPSHOT) | `github:shohamyamin/trino@dd149db290d2e9257bab05da729a5af80a66cabc` | 18.13 s | -1.0% | 45.78 s | -1.2% | 4 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@dd149db290d`: 1 commit(s)
  1. Avoid redundant pivot comparisons in PagesIndex (`dd149db290d`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
