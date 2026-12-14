## ldbench: engine-cook: validated empty Iceberg inputs under OPA

Testing: Test exact pinned-snapshot emptiness proof under OPA for many independent empty inputs, with a nonempty wide-table control. Compare w03 CPU, results, OPA requests, storage metrics and latency.

Logistics access control (ldbench) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 4.30 s | baseline | 293 ms | baseline | 2 | 0 | 0 | 0 |
| change-d74ad450a321a4b035824023129ce2/default (485-SNAPSHOT) | `github:shohamyamin/trino@d74ad450a321a4b035824023129ce2ddd4fff26b` | 3.04 s | -17.9% | 206 ms | -50.4% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@d74ad450a32`: 2 commit(s)
  1. Prune validated empty scans before exchange planning (`db81fc8ddc3`)
  1. Isolate Iceberg empty scan proofs from predicate inference (`d74ad450a32`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| w03 | change-d74ad450a321a4b035824023129ce2/default | -37.3% [-52%, -27%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| w03 | change-d74ad450a321a4b035824023129ce2/default | -78.6% [-81%, -69%] | yes |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default | change-d74ad450a321a4b035824023129ce2/default |
|---|---|---|
| w02 | 1,007 | 1,007 |
| w03 | 3,502 | 3,502 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
