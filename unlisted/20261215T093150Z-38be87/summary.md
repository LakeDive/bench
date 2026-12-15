## ldbench: cook-ice: colocate small joins (cook-ice-colocated-islands) + merge mixed layers (cook-ice-mixed-layers) vs upstream-7ac2725

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 22.04 s | baseline | 52.93 s | baseline | 7 | 0 | 0 | 0 |
| change-079e17fafebf0628e78aa2ee752aa8/default (485-SNAPSHOT) | `github:shohamyamin/trino@079e17fafebf0628e78aa2ee752aa84bb5507bda` | 22.36 s | +1.1% | 53.58 s | +0.8% | 7 | 0 | 0 | 0 |
| target2-cc5d608c5741f1fe4f32a48f44b2dd/default (485-SNAPSHOT) | `github:shohamyamin/trino@cc5d608c5741f1fe4f32a48f44b2dd60b10a48b8` | 22.19 s | +0.2% | 53.52 s | +0.9% | 7 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-colocated-islands` (`shohamyamin/trino@079e17fafeb`): 2 commit(s)
  1. Colocate small inner join trees on a single connector bucket (`dac243921c3`)
  1. Respect exact partitioning for small joins (`079e17fafeb`)
- **target2** `cook-ice-mixed-layers` (`shohamyamin/trino@cc5d608c574`): 2 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)
  1. Merge mixed join layers in expanded recursive unions (`cc5d608c574`)

No significant per-query timing changes.

_Results are derived from TPC-H and are not comparable to published TPC-H results._
