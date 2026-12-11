## ldbench: Final PR check: join columnar build output (pr/join-columnar-build-output) vs upstream-9416c94

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 73.74 s | baseline | 175.68 s | baseline | 22 | 0 | 0 | 0 |
| change-a6820152d1ca925cb7b951c571ecbe/default (485-SNAPSHOT) | `github:shohamyamin/trino@a6820152d1ca925cb7b951c571ecbe63886dcaae` | 70.95 s | -3.5% | 170.19 s | -2.2% | 22 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/join-columnar-build-output` (`shohamyamin/trino@a6820152d1c`): 1 commit(s)
  1. Copy join build rows in bulk per build page (`a6820152d1c`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q13 | change-a6820152d1ca925cb7b951c571ecbe/default | -25.4% [-28%, -22%] |  |
| q12 | change-a6820152d1ca925cb7b951c571ecbe/default | -11.1% [-15%, -3%] |  |
| q14 | change-a6820152d1ca925cb7b951c571ecbe/default | -8.8% [-13%, -3%] |  |
| q08 | change-a6820152d1ca925cb7b951c571ecbe/default | -7.5% [-13%, -5%] |  |
| q09 | change-a6820152d1ca925cb7b951c571ecbe/default | -6.3% [-10%, -4%] |  |
| q07 | change-a6820152d1ca925cb7b951c571ecbe/default | -6.2% [-10%, -1%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q13 | change-a6820152d1ca925cb7b951c571ecbe/default | -18.9% [-22%, -16%] |  |
| q09 | change-a6820152d1ca925cb7b951c571ecbe/default | -9.8% [-11%, -8%] |  |

_Results are derived from TPC-H and are not comparable to published TPC-H results._
