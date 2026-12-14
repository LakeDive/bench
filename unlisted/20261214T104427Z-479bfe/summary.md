## ldbench: engine-cook: independent tagged layers hierarchy confirmation

Testing: After the q01,q04,q07 screen in #64, measure the same tagged broadcast layers SHA across all hierarchy queries. Check wall time, CPU, physical input, memory, failures and answer parity.

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 157.66 s | baseline | 58.05 s | baseline | 20 | 0 | 0 | 0 |
| change-c93d2b83d2a60d45b7dd7b4e1fa66e/default (485-SNAPSHOT) | `github:shohamyamin/trino@c93d2b83d2a60d45b7dd7b4e1fa66eefda516d4c` | 96.00 s | -35.2% | 44.09 s | -19.7% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@c93d2b83d2a`: 1 commit(s)
  1. Merge replicated join layers in expanded recursive unions (`c93d2b83d2a`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -57.8% [-60%, -50%] | yes |
| q20 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -57.5% [-59%, -55%] | yes |
| q08 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -56.6% [-57%, -51%] | yes |
| q15 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -53.6% [-57%, -52%] | yes |
| q04 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -50.1% [-53%, -48%] | yes |
| q16 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -44.1% [-49%, -42%] | yes |
| q19 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -43.2% [-46%, -40%] | yes |
| q10 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -41.4% [-45%, -36%] | yes |
| q01 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -39.8% [-47%, -29%] | yes |
| q09 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -38.0% [-43%, -35%] | yes |
| q11 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -36.5% [-40%, -31%] | yes |
| q14 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -34.3% [-37%, -31%] | yes |
| q13 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -30.1% [-34%, -26%] | yes |
| q18 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -19.7% [-21%, -11%] |  |
| q17 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -17.4% [-26%, -12%] |  |

17 significant changes in total (17 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -51.0% [-56%, -41%] | yes |
| q08 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -50.6% [-53%, -44%] | yes |
| q01 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -29.1% [-42%, -8%] | yes |
| q20 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -26.0% [-31%, -23%] | yes |
| q04 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -25.2% [-30%, -20%] | yes |
| q09 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -22.3% [-25%, -19%] | yes |
| q16 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -21.2% [-24%, -19%] | yes |
| q15 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -20.1% [-25%, -17%] | yes |
| q14 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -16.3% [-20%, -10%] | yes |
| q10 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -16.3% [-24%, -12%] | yes |
| q17 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -14.5% [-21%, -2%] |  |
| q19 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -14.5% [-18%, -9%] | yes |
| q11 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -14.0% [-20%, -7%] | yes |
| q13 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -13.7% [-20%, -4%] | yes |
| q18 | change-c93d2b83d2a60d45b7dd7b4e1fa66e/default | -11.8% [-15%, -6%] |  |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
