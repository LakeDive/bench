## ldbench: engine-cook: OPA wide projections and compact mixed aggregation state

Testing: Independent screens versus the same baseline. First target w01 CPU with w02 guard for linear projection binding. Second target j30,j15,j05 peak total reservation for mixed distinct state compaction. Inspect OPA counts, plans, fingerprints, CPU and wall time for both.

Logistics access control (ldbench) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 9.79 s | baseline | 10.17 s | baseline | 5 | 0 | 0 | 0 |
| change-86360f275ce77cbd6b5ee031560f5f/default (485-SNAPSHOT) | `github:shohamyamin/trino@86360f275ce77cbd6b5ee031560f5f78c572ef25` | 10.27 s | +3.7% | 10.40 s | +3.3% | 5 | 0 | 0 | 0 |
| target2-66534763fae0ac0f4a1f3f21c9e2cf/default (485-SNAPSHOT) | `github:shohamyamin/trino@66534763fae0ac0f4a1f3f21c9e2cf1a5039a0d1` | 9.83 s | -0.9% | 10.01 s | -2.6% | 5 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@86360f275ce`: 1 commit(s)
  1. Avoid repeated Parquet schema merges in Iceberg (`86360f275ce`)
- **target2** `shohamyamin/trino@66534763fae`: 1 commit(s)
  1. Compact ordinary aggregate states in mixed distinct plans (`66534763fae`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| j15 | target2-66534763fae0ac0f4a1f3f21c9e2cf/default | -11.1% [-14%, -1%] |  |
| j05 | target2-66534763fae0ac0f4a1f3f21c9e2cf/default | +7.4% [+3%, +18%] |  |
| j05 | change-86360f275ce77cbd6b5ee031560f5f/default | +10.5% [+5%, +21%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| j15 | target2-66534763fae0ac0f4a1f3f21c9e2cf/default | -8.5% [-11%, -6%] |  |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default | change-86360f275ce77cbd6b5ee031560f5f/default | target2-66534763fae0ac0f4a1f3f21c9e2cf/default |
|---|---|---|---|
| w01 | 1,007 | 1,007 | 1,007 |
| w02 | 1,007 | 1,007 | 1,007 |
| j30 | 305 | 305 | 305 |
| j15 | 156 | 156 | 156 |
| j05 | 56 | 56 | 56 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
