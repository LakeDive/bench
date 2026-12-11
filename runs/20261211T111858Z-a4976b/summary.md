## ldbench: Share common fragments: TPC-DS, enabled + as pushed (default off) vs upstream-83382a0

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-83382a09e1dc8a01e768a1b77eee5b/default (485-SNAPSHOT) | `github:trinodb/trino@83382a09e1dc8a01e768a1b77eee5bc71dfe2bda` | 203.28 s | baseline | 555.97 s | baseline | 99 | 0 | 0 | 0 |
| change-22c76ec76d25ae934c351a39167711/default (485-SNAPSHOT) | `github:shohamyamin/trino@22c76ec76d25ae934c351a39167711e59be65b36` | 179.36 s | -4.7% | 477.41 s | -4.6% | 99 | 0 | 0 | 0 |
| target2-f8005dc6c2cced5c5e953c12534c3a/default (485-SNAPSHOT) | `github:shohamyamin/trino@f8005dc6c2cced5c5e953c12534c3a3f65d8f853` | 205.12 s | +0.4% | 558.73 s | +0.2% | 99 | 0 | 0 | 0 |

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
| q47 | change-22c76ec76d25ae934c351a39167711/default | -66.2% [-67%, -64%] | yes |
| q57 | change-22c76ec76d25ae934c351a39167711/default | -61.2% [-62%, -60%] | yes |
| q14 | change-22c76ec76d25ae934c351a39167711/default | -53.8% [-54%, -53%] | yes |
| q44 | change-22c76ec76d25ae934c351a39167711/default | -44.5% [-45%, -43%] | yes |
| q23 | change-22c76ec76d25ae934c351a39167711/default | -10.4% [-12%, -7%] | yes |
| q83 | change-22c76ec76d25ae934c351a39167711/default | -9.3% [-17%, -3%] | yes |
| q24 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -9.0% [-12%, -6%] | yes |
| q20 | change-22c76ec76d25ae934c351a39167711/default | -8.7% [-13%, -2%] | yes |
| q28 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -8.3% [-11%, -2%] | yes |
| q15 | change-22c76ec76d25ae934c351a39167711/default | -7.4% [-11%, -2%] | yes |
| q58 | change-22c76ec76d25ae934c351a39167711/default | -7.3% [-12%, -5%] | yes |
| q27 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -6.9% [-12%, -1%] | yes |
| q45 | change-22c76ec76d25ae934c351a39167711/default | -6.4% [-11%, -1%] | yes |
| q60 | change-22c76ec76d25ae934c351a39167711/default | -5.7% [-8%, -3%] | yes |
| q53 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +9.7% [+5%, +18%] | yes |

18 significant changes in total (15 faster, 3 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-22c76ec76d25ae934c351a39167711/default | -66.7% [-68%, -66%] | yes |
| q57 | change-22c76ec76d25ae934c351a39167711/default | -62.0% [-63%, -61%] | yes |
| q14 | change-22c76ec76d25ae934c351a39167711/default | -56.1% [-57%, -55%] | yes |
| q44 | change-22c76ec76d25ae934c351a39167711/default | -47.7% [-48%, -47%] | yes |
| q01 | change-22c76ec76d25ae934c351a39167711/default | -20.9% [-30%, -1%] | yes |
| q23 | change-22c76ec76d25ae934c351a39167711/default | -11.4% [-13%, -8%] | yes |
| q43 | change-22c76ec76d25ae934c351a39167711/default | -7.1% [-10%, -1%] | yes |
| q43 | target2-f8005dc6c2cced5c5e953c12534c3a/default | -5.1% [-8%, -2%] | yes |
| q81 | change-22c76ec76d25ae934c351a39167711/default | +5.1% [+1%, +8%] | yes |
| q32 | target2-f8005dc6c2cced5c5e953c12534c3a/default | +8.0% [+1%, +10%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q47 | change-22c76ec76d25ae934c351a39167711/default | 401.4 MB | 133.8 MB | -66.7% | yes |
| q57 | change-22c76ec76d25ae934c351a39167711/default | 191.8 MB | 63.9 MB | -66.7% | yes |
| q44 | change-22c76ec76d25ae934c351a39167711/default | 527.0 MB | 263.5 MB | -50.0% | yes |
| q01 | change-22c76ec76d25ae934c351a39167711/default | 50.0 MB | 25.9 MB | -48.2% | yes |
| q14 | change-22c76ec76d25ae934c351a39167711/default | 2.0 GB | 1.1 GB | -43.7% | yes |
| q81 | change-22c76ec76d25ae934c351a39167711/default | 41.2 MB | 24.8 MB | -39.8% | yes |
| q30 | change-22c76ec76d25ae934c351a39167711/default | 33.8 MB | 24.6 MB | -27.2% | yes |
| q23 | change-22c76ec76d25ae934c351a39167711/default | 1.3 GB | 1.1 GB | -17.4% | yes |
| q83 | change-22c76ec76d25ae934c351a39167711/default | 39.8 MB | 33.5 MB | -15.7% | yes |
| q38 | change-22c76ec76d25ae934c351a39167711/default | 58.7 MB | 50.7 MB | -13.7% | yes |
| q87 | change-22c76ec76d25ae934c351a39167711/default | 58.7 MB | 50.7 MB | -13.7% | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
