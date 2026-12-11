## ldbench: Share common fragments: TPC-H, enabled + as pushed (default off) vs upstream-83382a0

TPC-H (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-83382a09e1dc8a01e768a1b77eee5b/default (485-SNAPSHOT) | `github:trinodb/trino@83382a09e1dc8a01e768a1b77eee5bc71dfe2bda` | 70.41 s | baseline | 169.61 s | baseline | 22 | 0 | 0 | 0 |
| change-22c76ec76d25ae934c351a39167711/default (485-SNAPSHOT) | `github:shohamyamin/trino@22c76ec76d25ae934c351a39167711e59be65b36` | 69.87 s | -2.1% | 167.63 s | -2.8% | 22 | 0 | 0 | 0 |
| target2-f8005dc6c2cced5c5e953c12534c3a/default (485-SNAPSHOT) | `github:shohamyamin/trino@f8005dc6c2cced5c5e953c12534c3a3f65d8f853` | 70.94 s | +0.1% | 171.32 s | +0.5% | 22 | 0 | 0 | 0 |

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
| q15 | change-22c76ec76d25ae934c351a39167711/default | -42.3% [-45%, -39%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q15 | change-22c76ec76d25ae934c351a39167711/default | -48.0% [-49%, -47%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q15 | change-22c76ec76d25ae934c351a39167711/default | 914.1 MB | 458.5 MB | -49.8% | yes |

**Result sets differ between configurations:** q11

_Results are derived from TPC-H and are not comparable to published TPC-H results._
