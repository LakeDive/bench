## ldbench: cook-ice: merge replicated join layers (cook-ice-tagged-layers) THOROUGH hierarchy SF1 vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 190.25 s | baseline | 71.55 s | baseline | 20 | 0 | 0 | 0 |
| change-c93d2b83d2a60d45b7dd7b4e1fa66e/default (485-SNAPSHOT) | `github:shohamyamin/trino@c93d2b83d2a60d45b7dd7b4e1fa66eefda516d4c` | 130.16 s | -28.2% | 57.19 s | -15.4% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-tagged-layers` (`shohamyamin/trino@c93d2b83d2a`): 1 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q20 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -50.2% [-54%, -47%] | yes |
| q08 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -48.1% [-51%, -46%] | yes |
| q15 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -47.9% [-50%, -47%] | yes |
| q07 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -46.4% [-50%, -44%] | yes |
| q04 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -42.2% [-45%, -38%] | yes |
| q16 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -37.1% [-43%, -34%] | yes |
| q09 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -35.8% [-40%, -32%] | yes |
| q10 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -32.6% [-35%, -27%] | yes |
| q11 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -31.8% [-36%, -27%] | yes |
| q01 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -31.6% [-37%, -25%] | yes |
| q19 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -28.6% [-31%, -27%] | yes |
| q14 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -27.7% [-31%, -23%] | yes |
| q13 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -25.9% [-30%, -22%] | yes |
| q17 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -11.6% [-16%, -8%] |  |
| q18 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -8.9% [-14%, -4%] |  |

16 significant changes in total (16 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q08 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -49.5% [-51%, -43%] | yes |
| q07 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -45.0% [-47%, -42%] | yes |
| q01 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -29.8% [-35%, -23%] | yes |
| q20 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -19.0% [-23%, -15%] | yes |
| q04 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -18.8% [-26%, -10%] | yes |
| q11 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -16.1% [-25%, -10%] | yes |
| q13 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -14.4% [-21%, -9%] | yes |
| q14 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -13.7% [-17%, -7%] | yes |
| q10 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -13.0% [-20%, -8%] | yes |
| q15 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -12.1% [-15%, -10%] | yes |
| q09 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -11.7% [-15%, -7%] | yes |
| q16 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -11.3% [-16%, -8%] | yes |
| q19 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -8.2% [-13%, -6%] | yes |
| q17 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -7.4% [-12%, -1%] |  |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
