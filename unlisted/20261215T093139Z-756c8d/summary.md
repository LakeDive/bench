## ldbench: cook-ice: reuse symbol mappings (cook-ice-owned-renaming) + merge replicated layers (cook-ice-tagged-layers) vs upstream-7ac2725

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 153.53 s | baseline | 57.59 s | baseline | 20 | 0 | 0 | 0 |
| change-a22543185e5b70bd2a2f7cfa931d21/default (485-SNAPSHOT) | `github:shohamyamin/trino@a22543185e5b70bd2a2f7cfa931d21c2f1da693c` | 136.40 s | -11.8% | 56.21 s | -3.0% | 20 | 0 | 0 | 0 |
| target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default (485-SNAPSHOT) | `github:shohamyamin/trino@c93d2b83d2a60d45b7dd7b4e1fa66eefda516d4c` | 93.58 s | -35.3% | 43.09 s | -20.6% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-owned-renaming` (`shohamyamin/trino@a22543185e5`): 1 commit(s)
  1. Reuse symbol mappings along unary plans during reallocation (`a22543185e5`)
- **target2** `cook-ice-tagged-layers` (`shohamyamin/trino@c93d2b83d2a`): 1 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q08 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -56.2% [-58%, -54%] | yes |
| q07 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -56.0% [-58%, -55%] | yes |
| q20 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -54.8% [-58%, -53%] | yes |
| q15 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -54.3% [-57%, -51%] | yes |
| q04 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -49.1% [-52%, -45%] | yes |
| q16 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -45.1% [-48%, -42%] | yes |
| q10 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -41.9% [-46%, -39%] | yes |
| q01 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -41.8% [-48%, -31%] | yes |
| q09 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -40.8% [-45%, -37%] | yes |
| q19 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -39.5% [-43%, -34%] | yes |
| q11 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -36.4% [-42%, -33%] | yes |
| q13 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -32.6% [-37%, -26%] | yes |
| q14 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -32.3% [-37%, -29%] | yes |
| q12 | change-a22543185e5b70bd2a2f7cfa931d21/default | -24.4% [-29%, -15%] |  |
| q17 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -20.3% [-28%, -15%] |  |

34 significant changes in total (34 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -51.6% [-54%, -48%] | yes |
| q08 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -51.5% [-55%, -47%] | yes |
| q01 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -37.3% [-45%, -15%] | yes |
| q04 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -27.6% [-32%, -21%] | yes |
| q20 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -27.3% [-32%, -22%] | yes |
| q09 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -21.8% [-24%, -19%] | yes |
| q15 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -21.2% [-23%, -17%] | yes |
| q16 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -20.5% [-23%, -19%] | yes |
| q10 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -19.6% [-27%, -15%] | yes |
| q11 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -16.7% [-21%, -9%] | yes |
| q19 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -15.7% [-20%, -12%] | yes |
| q13 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -13.8% [-19%, -4%] | yes |
| q14 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -13.3% [-18%, -10%] | yes |
| q17 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -12.4% [-17%, -7%] |  |
| q18 | target2-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -11.3% [-13%, -4%] |  |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
