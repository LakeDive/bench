## ldbench: cook-ice: prune empty scans (cook-ice-empty-manifests) + reuse build labels (cook-ice-factorized-star) vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x INTEL(R) XEON(R) PLATINUM 8573C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 23.19 s | baseline | 59.09 s | baseline | 10 | 0 | 0 | 0 |
| change-d74ad450a321a4b035824023129ce2/default (485-SNAPSHOT) | `github:shohamyamin/trino@d74ad450a321a4b035824023129ce2ddd4fff26b` | 22.92 s | -2.8% | 58.51 s | -2.5% | 10 | 0 | 0 | 0 |
| target2-0ee92a5261f68ed23cdd95bc8a0e2f/default (485-SNAPSHOT) | `github:shohamyamin/trino@0ee92a5261f68ed23cdd95bc8a0e2f9630e6eb7f` | 18.57 s | -6.0% | 41.68 s | -7.8% | 10 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-empty-manifests` (`shohamyamin/trino@d74ad450a32`): 2 commit(s)
  1. Prune validated empty scans before exchange planning (`db81fc8ddc3`)
  1. Isolate Iceberg empty scan proofs from predicate inference (`d74ad450a32`)
- **target2** `cook-ice-factorized-star` (`shohamyamin/trino@0ee92a5261f`): 2 commit(s)
  1. Reuse build label tuples across grouped replicated joins (`0156b3d6164`)
  1. Admit tuple caches only for eligible intermediate aggregations (`0ee92a5261f`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | target2-0ee92a5261f68ed23cdd95bc8a0e2f/default | -33.5% [-39%, -29%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | target2-0ee92a5261f68ed23cdd95bc8a0e2f/default | -40.3% [-42%, -38%] |  |
| q42 | change-d74ad450a321a4b035824023129ce2/default | -5.2% [-30%, -2%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
