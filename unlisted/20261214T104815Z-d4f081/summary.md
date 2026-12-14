## ldbench: engine-cook: byte-oriented exact filters under OPA

Testing: Targeted query screen for exact VARCHAR dynamic domains after the remote JMH container failed to launch. Compare CPU and result fingerprints using identical entitlement policies.

Logistics access control (ldbench) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 5.50 s | baseline | 4.64 s | baseline | 3 | 0 | 0 | 0 |
| change-6b51c35f234c8b257fb5f3872f3162/default (485-SNAPSHOT) | `github:shohamyamin/trino@6b51c35f234c8b257fb5f3872f3162a9d1fbd1c9` | 5.41 s | -0.4% | 4.55 s | -2.7% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@6b51c35f234`: 1 commit(s)
  1. Order and probe varchar dynamic filters using raw bytes (`6b51c35f234`)

No significant per-query timing changes.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| j05_in | change-6b51c35f234c8b257fb5f3872f3162/default | -5.9% [-12%, -2%] |  |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default | change-6b51c35f234c8b257fb5f3872f3162/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |
| j05_in | 98 | 98 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
