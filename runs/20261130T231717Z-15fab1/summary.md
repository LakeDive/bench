## ldbench: Final PR check: columnar filter fast path (pr/columnar-filter-fastpath) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 198.11 s | baseline | 533.10 s | baseline | 99 | 0 | 0 | 0 |
| change-c66c487bcc3364eeb969fa65a51709/default (485-SNAPSHOT) | `github:shohamyamin/trino@c66c487bcc3364eeb969fa65a51709d57631ceb8` | 181.58 s | -11.1% | 477.04 s | -17.7% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/columnar-filter-fastpath` (`shohamyamin/trino@c66c487bcc3`): 2 commit(s)
  1. Evaluate numeric comparisons with raw array loops (`a5fb3a0f6a0`)
  1. Evaluate BETWEEN comparisons in one pass (`c66c487bcc3`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q69 | change-c66c487bcc3364eeb969fa65a51709/default | -31.0% [-35%, -26%] |  |
| q09 | change-c66c487bcc3364eeb969fa65a51709/default | -30.9% [-34%, -28%] |  |
| q92 | change-c66c487bcc3364eeb969fa65a51709/default | -27.7% [-40%, -11%] |  |
| q32 | change-c66c487bcc3364eeb969fa65a51709/default | -26.3% [-34%, -16%] |  |
| q28 | change-c66c487bcc3364eeb969fa65a51709/default | -25.9% [-28%, -18%] |  |
| q55 | change-c66c487bcc3364eeb969fa65a51709/default | -23.3% [-29%, -20%] |  |
| q77 | change-c66c487bcc3364eeb969fa65a51709/default | -22.7% [-25%, -20%] |  |
| q42 | change-c66c487bcc3364eeb969fa65a51709/default | -22.2% [-31%, -19%] |  |
| q63 | change-c66c487bcc3364eeb969fa65a51709/default | -22.1% [-27%, -18%] |  |
| q25 | change-c66c487bcc3364eeb969fa65a51709/default | -21.5% [-29%, -11%] |  |
| q31 | change-c66c487bcc3364eeb969fa65a51709/default | -21.1% [-24%, -17%] |  |
| q71 | change-c66c487bcc3364eeb969fa65a51709/default | -20.3% [-26%, -11%] |  |
| q17 | change-c66c487bcc3364eeb969fa65a51709/default | -20.3% [-23%, -15%] |  |
| q05 | change-c66c487bcc3364eeb969fa65a51709/default | -20.2% [-26%, -12%] |  |
| q15 | change-c66c487bcc3364eeb969fa65a51709/default | -20.2% [-33%, -8%] |  |

60 significant changes in total (60 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q32 | change-c66c487bcc3364eeb969fa65a51709/default | -51.5% [-58%, -45%] |  |
| q69 | change-c66c487bcc3364eeb969fa65a51709/default | -44.0% [-45%, -43%] |  |
| q09 | change-c66c487bcc3364eeb969fa65a51709/default | -42.4% [-43%, -42%] |  |
| q92 | change-c66c487bcc3364eeb969fa65a51709/default | -41.4% [-44%, -36%] |  |
| q10 | change-c66c487bcc3364eeb969fa65a51709/default | -40.0% [-44%, -39%] |  |
| q42 | change-c66c487bcc3364eeb969fa65a51709/default | -38.1% [-40%, -34%] |  |
| q52 | change-c66c487bcc3364eeb969fa65a51709/default | -37.6% [-39%, -26%] |  |
| q55 | change-c66c487bcc3364eeb969fa65a51709/default | -37.3% [-39%, -35%] |  |
| q20 | change-c66c487bcc3364eeb969fa65a51709/default | -36.0% [-47%, -31%] |  |
| q06 | change-c66c487bcc3364eeb969fa65a51709/default | -35.9% [-38%, -33%] |  |
| q58 | change-c66c487bcc3364eeb969fa65a51709/default | -33.4% [-39%, -31%] |  |
| q02 | change-c66c487bcc3364eeb969fa65a51709/default | -32.4% [-37%, -22%] |  |
| q25 | change-c66c487bcc3364eeb969fa65a51709/default | -32.0% [-33%, -30%] |  |
| q56 | change-c66c487bcc3364eeb969fa65a51709/default | -31.9% [-33%, -31%] |  |
| q53 | change-c66c487bcc3364eeb969fa65a51709/default | -31.2% [-33%, -30%] |  |

71 significant CPU time changes in total; the 15 largest are listed.

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
