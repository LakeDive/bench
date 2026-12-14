## ldbench: engine-cook: mixed partitioned and replicated join layers

Testing: Extend independent tagged join layers to distributed chains containing both replicated and partitioned joins after #69. Check fragment count, wall time, CPU and answers.

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-distributed: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 2 worker(s), 4g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 67.64 s | baseline | 20.74 s | baseline | 3 | 0 | 0 | 0 |
| change-cc5d608c5741f1fe4f32a48f44b2dd/default (485-SNAPSHOT) | `github:shohamyamin/trino@cc5d608c5741f1fe4f32a48f44b2dd60b10a48b8` | 46.10 s | -31.4% | 18.72 s | -10.3% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@cc5d608c574`: 2 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)
  1. Merge mixed join layers in expanded recursive unions (`cc5d608c574`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-cc5d608c5741f1fe4f32a48f44b2dd/default | -37.5% [-45%, -30%] | yes |
| q04 | change-cc5d608c5741f1fe4f32a48f44b2dd/default | -28.6% [-41%, -13%] | yes |
| q01 | change-cc5d608c5741f1fe4f32a48f44b2dd/default | -27.5% [-46%, -2%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q04 | change-cc5d608c5741f1fe4f32a48f44b2dd/default | -8.5% [-26%, -3%] | yes |
| q07 | change-cc5d608c5741f1fe4f32a48f44b2dd/default | -7.2% [-23%, -5%] | yes |

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
