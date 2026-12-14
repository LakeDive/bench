## ldbench: engine-cook: exact factorized grouping of repeated star labels

Testing: Screen dictionary-preserving local joins and exact grouping reuse on repeated star aggregations, targeting CPU. Check qualification answers, plans, memory and allocation profiles.

TPC-DS (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 4.51 s | baseline | 5.88 s | baseline | 2 | 0 | 0 | 2 |
| change-0ee92a5261f68ed23cdd95bc8a0e2f/default (485-SNAPSHOT) | `github:shohamyamin/trino@0ee92a5261f68ed23cdd95bc8a0e2f9630e6eb7f` | 3.89 s | -14.8% | 4.80 s | -19.2% | 2 | 0 | 0 | 2 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@0ee92a5261f`: 2 commit(s)
  1. Reuse build label tuples across grouped replicated joins (`0156b3d6164`)
  1. Admit tuple caches only for eligible intermediate aggregations (`0ee92a5261f`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
