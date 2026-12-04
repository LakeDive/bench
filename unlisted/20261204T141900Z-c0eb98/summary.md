## ldbench: Trino shared fragments: exchange queues and planner allocation

Testing: Compare two independent incremental changes against the existing fragment-sharing fork commit: compact per-consumer page queues and reduced bookkeeping during planner subtree comparisons.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 20.10 s | baseline | 49.47 s | baseline | 3 | 0 | 0 | 0 |
| change-4e61194b1b9dfe7c065eaed3c3d3f0/default (485-SNAPSHOT) | `github:shohamyamin/trino@4e61194b1b9dfe7c065eaed3c3d3f091422e31dc` | 21.76 s | +6.1% | 53.11 s | +4.9% | 3 | 0 | 0 | 0 |
| target2-a6e06c556b5ddd8372e3140b211c00/default (485-SNAPSHOT) | `github:shohamyamin/trino@a6e06c556b5ddd8372e3140b211c0025ef20e5dc` | 19.98 s | +0.6% | 47.74 s | -2.8% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@4e61194b1b9`: 1 commit(s)
  1. Reduce allocations in exchange client queues (`4e61194b1b9`)
- **target2** `shohamyamin/trino@a6e06c556b5`: 1 commit(s)
  1. Streamline common fragment node matching (`a6e06c556b5`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
