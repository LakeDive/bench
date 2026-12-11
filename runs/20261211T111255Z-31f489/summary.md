## ldbench: Share common fragments: ClickBench, enabled + as pushed (default off) vs upstream-83382a0

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-83382a09e1dc8a01e768a1b77eee5b/default (485-SNAPSHOT) | `github:trinodb/trino@83382a09e1dc8a01e768a1b77eee5bc71dfe2bda` | 32.57 s | baseline | 81.56 s | baseline | 43 | 0 | 0 | 0 |
| change-22c76ec76d25ae934c351a39167711/default (485-SNAPSHOT) | `github:shohamyamin/trino@22c76ec76d25ae934c351a39167711e59be65b36` | 32.55 s | -2.5% | 81.71 s | -5.0% | 43 | 0 | 0 | 0 |
| target2-f8005dc6c2cced5c5e953c12534c3a/default (485-SNAPSHOT) | `github:shohamyamin/trino@f8005dc6c2cced5c5e953c12534c3a3f65d8f853` | 33.06 s | -1.2% | 81.81 s | -4.3% | 43 | 0 | 0 | 0 |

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
| q00 | change-22c76ec76d25ae934c351a39167711/default | -21.0% [-31%, -2%] |  |
| q20 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -7.6% [-13%, -2%] |  |
| q18 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +7.2% [+2%, +13%] | yes |
| q29 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +8.5% [+7%, +12%] |  |
| q32 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +9.2% [+4%, +15%] | yes |
| q29 | change-22c76ec76d25ae934c351a39167711/default | +11.5% [+8%, +18%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q19 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -27.0% [-40%, -1%] |  |
| q15 | change-22c76ec76d25ae934c351a39167711/default | -5.4% [-9%, -1%] |  |
| q29 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +9.2% [+8%, +13%] |  |
| q29 | change-22c76ec76d25ae934c351a39167711/default | +11.9% [+8%, +18%] |  |

**Result sets differ between configurations:** q03, q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
