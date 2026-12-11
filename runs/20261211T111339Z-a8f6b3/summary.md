## ldbench: Share common fragments: OPA row filters on an entitlement table, enabled + as pushed (default off) vs upstream-83382a0

Logistics access control (ldbench) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-83382a09e1dc8a01e768a1b77eee5b/default (485-SNAPSHOT) | `github:trinodb/trino@83382a09e1dc8a01e768a1b77eee5bc71dfe2bda` | 98.94 s | baseline | 182.98 s | baseline | 32 | 0 | 0 | 0 |
| change-22c76ec76d25ae934c351a39167711/default (485-SNAPSHOT) | `github:shohamyamin/trino@22c76ec76d25ae934c351a39167711e59be65b36` | 89.57 s | -6.3% | 152.32 s | -10.3% | 32 | 0 | 0 | 0 |
| target2-f8005dc6c2cced5c5e953c12534c3a/default (485-SNAPSHOT) | `github:shohamyamin/trino@f8005dc6c2cced5c5e953c12534c3a3f65d8f853` | 98.87 s | -0.7% | 182.68 s | -0.8% | 32 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-83382a0` (`trinodb/trino@83382a09e1d`)):

- **change** `pr/share-common-fragments+enabled` (`shohamyamin/trino@22c76ec76d2`): 4 commit(s)
  1. Support several consumers in output buffers (`73c8585cff7`)
  1. Schedule fragments that have several consumers (`d2424528169`)
  1. Share identical fragments between consumers (`f8005dc6c2c`)
  1. Enable sharing of common fragments by default (`22c76ec76d2`)
- **target2** `pr/share-common-fragments` (`shohamyamin/trino@f8005dc6c2c`): 3 commit(s)
  1. Support several consumers in output buffers (`73c8585cff7`)
  1. Schedule fragments that have several consumers (`d2424528169`)
  1. Share identical fragments between consumers (`f8005dc6c2c`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| j15_in | change-22c76ec76d25ae934c351a39167711/default | -19.6% [-21%, -17%] | yes |
| j15_exists | change-22c76ec76d25ae934c351a39167711/default | -19.2% [-20%, -18%] | yes |
| j30_in | change-22c76ec76d25ae934c351a39167711/default | -19.1% [-21%, -17%] | yes |
| j30_exists | change-22c76ec76d25ae934c351a39167711/default | -18.4% [-21%, -17%] | yes |
| j05_in_wide | change-22c76ec76d25ae934c351a39167711/default | -17.1% [-19%, -12%] | yes |
| j05_exists_wide | change-22c76ec76d25ae934c351a39167711/default | -14.3% [-17%, -12%] | yes |
| j05_exists | change-22c76ec76d25ae934c351a39167711/default | -12.6% [-16%, -10%] | yes |
| m05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | -12.6% [-14%, -9%] | yes |
| j05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | -11.6% [-14%, -9%] | yes |
| j05_in | change-22c76ec76d25ae934c351a39167711/default | -8.5% [-12%, -7%] | yes |
| j05_exists_narrow | change-22c76ec76d25ae934c351a39167711/default | -7.7% [-14%, -5%] | yes |
| i04 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -6.7% [-21%, -1%] | yes |
| j05_in_narrow | change-22c76ec76d25ae934c351a39167711/default | -6.0% [-13%, -1%] | yes |
| i04 | change-22c76ec76d25ae934c351a39167711/default | -5.4% [-19%, -1%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| j15_in | change-22c76ec76d25ae934c351a39167711/default | -29.7% [-30%, -29%] | yes |
| j15_exists | change-22c76ec76d25ae934c351a39167711/default | -29.6% [-31%, -28%] | yes |
| j30_exists | change-22c76ec76d25ae934c351a39167711/default | -28.0% [-29%, -26%] | yes |
| j30_in | change-22c76ec76d25ae934c351a39167711/default | -27.1% [-29%, -26%] | yes |
| m05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | -26.5% [-28%, -25%] | yes |
| j05_in_wide | change-22c76ec76d25ae934c351a39167711/default | -26.2% [-30%, -23%] | yes |
| j05_exists_wide | change-22c76ec76d25ae934c351a39167711/default | -25.6% [-28%, -24%] | yes |
| j05_exists | change-22c76ec76d25ae934c351a39167711/default | -22.6% [-24%, -21%] | yes |
| j05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | -21.6% [-23%, -19%] | yes |
| j05_in | change-22c76ec76d25ae934c351a39167711/default | -20.0% [-21%, -18%] | yes |
| j05_in_narrow | change-22c76ec76d25ae934c351a39167711/default | -17.3% [-19%, -14%] | yes |
| j05_exists_narrow | change-22c76ec76d25ae934c351a39167711/default | -16.6% [-18%, -15%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| j30_exists | change-22c76ec76d25ae934c351a39167711/default | 271.6 MB | 183.5 MB | -32.4% | yes |
| j30_in | change-22c76ec76d25ae934c351a39167711/default | 271.6 MB | 183.5 MB | -32.4% | yes |
| j15_exists | change-22c76ec76d25ae934c351a39167711/default | 140.8 MB | 98.3 MB | -30.2% | yes |
| j15_in | change-22c76ec76d25ae934c351a39167711/default | 140.8 MB | 98.3 MB | -30.2% | yes |
| m05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | 42.4 MB | 33.3 MB | -21.5% | yes |
| j05_mask_exists | change-22c76ec76d25ae934c351a39167711/default | 71.6 MB | 59.5 MB | -17.0% | yes |
| j05_exists_narrow | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |
| j05_in_narrow | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |
| j05_exists | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |
| j05_in | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |
| j05_exists_wide | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |
| j05_in_wide | change-22c76ec76d25ae934c351a39167711/default | 84.2 MB | 72.1 MB | -14.4% | yes |

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-83382a09e1dc8a01e768a1b77eee5b/default | change-22c76ec76d25ae934c351a39167711/default | target2-f8005dc6c2cced5c5e953c12534c3a/default |
|---|---|---|---|
| i01 | 8 | 8 | 8 |
| i02 | 8 | 8 | 8 |
| i03 | 1,042 | 1,042 | 1,042 |
| i04 | 1,055 | 1,055 | 1,055 |
| i05 | 10 | 10 | 10 |
| i06 | 13 | 13 | 13 |
| w01 | 6 | 6 | 6 |
| w02 | 6 | 6 | 6 |
| w03 | 562 | 562 | 562 |
| j01 | 6 | 6 | 6 |
| j05 | 22 | 22 | 22 |
| m05 | 22 | 22 | 22 |
| j01_simple | 6 | 6 | 6 |
| j01_exists | 10 | 10 | 10 |
| j01_in | 10 | 10 | 10 |
| j05_simple | 22 | 22 | 22 |
| j05_exists | 34 | 34 | 34 |
| j05_in | 34 | 34 | 34 |
| j05_exists_narrow | 34 | 34 | 34 |
| j05_in_narrow | 34 | 34 | 34 |
| j05_exists_wide | 34 | 34 | 34 |
| j05_in_wide | 34 | 34 | 34 |
| j05_mask | 34 | 34 | 34 |
| j05_mask_exists | 46 | 46 | 46 |
| j15_simple | 62 | 62 | 62 |
| j15_exists | 94 | 94 | 94 |
| j15_in | 94 | 94 | 94 |
| j30_simple | 122 | 122 | 122 |
| j30_exists | 184 | 184 | 184 |
| j30_in | 184 | 184 | 184 |
| m05_mask | 36 | 36 | 36 |
| m05_mask_exists | 48 | 48 | 48 |

</details>

**Result sets differ between configurations:** w02

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
