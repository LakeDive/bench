## ldbench: Trino share common fragments: TPC-DS SF10 (enabled + PR default off)

Testing: Compute identical plan fragments (copies of an inlined CTE) once and stream the output to all consumers. change = PR code with sharing enabled; more_targets = the PR as pushed (default off, must equal baseline).

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-8676e4921f45c176ad8f5a0a074504/default (485-SNAPSHOT) | `github:trinodb/trino@8676e4921f45c176ad8f5a0a074504ac92e2f1cd` | 224.64 s | baseline | 608.92 s | baseline | 99 | 0 | 0 | 0 |
| change-7030720e7a32b1fe04278d5d718a85/default (485-SNAPSHOT) | `github:shohamyamin/trino@7030720e7a32b1fe04278d5d718a85c1452d6ae7` | 201.47 s | -3.6% | 529.89 s | -3.8% | 99 | 0 | 0 | 0 |
| target2-2622ac37b0f1f0eeea8bfd3c1e038a/default (485-SNAPSHOT) | `github:shohamyamin/trino@2622ac37b0f1f0eeea8bfd3c1e038acd98ea7236` | 227.94 s | +0.9% | 614.42 s | +0.8% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@8676e4921f4`):

- **change** `shohamyamin/trino@7030720e7a3`: 4 commit(s)
  1. Support several consumers in output buffers (`72b7a000221`)
  1. Schedule fragments that have several consumers (`df348901603`)
  1. Share identical fragments between consumers (`2622ac37b0f`)
  1. Enable sharing of common fragments by default (`7030720e7a3`)
- **target2** `shohamyamin/trino@2622ac37b0f`: 3 commit(s)
  1. Support several consumers in output buffers (`72b7a000221`)
  1. Schedule fragments that have several consumers (`df348901603`)
  1. Share identical fragments between consumers (`2622ac37b0f`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-7030720e7a32b1fe04278d5d718a85/default | -62.4% [-64%, -61%] | yes |
| q57 | change-7030720e7a32b1fe04278d5d718a85/default | -59.2% [-61%, -56%] | yes |
| q14 | change-7030720e7a32b1fe04278d5d718a85/default | -51.3% [-52%, -51%] | yes |
| q44 | change-7030720e7a32b1fe04278d5d718a85/default | -42.9% [-44%, -41%] | yes |
| q83 | change-7030720e7a32b1fe04278d5d718a85/default | -13.7% [-27%, -4%] | yes |
| q23 | change-7030720e7a32b1fe04278d5d718a85/default | -7.0% [-10%, -6%] | yes |
| q80 | change-7030720e7a32b1fe04278d5d718a85/default | -6.5% [-12%, -2%] | yes |
| q02 | change-7030720e7a32b1fe04278d5d718a85/default | -6.5% [-12%, -1%] | yes |
| q51 | change-7030720e7a32b1fe04278d5d718a85/default | +6.6% [+3%, +10%] | yes |
| q46 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +6.6% [+0%, +14%] | yes |
| q59 | change-7030720e7a32b1fe04278d5d718a85/default | +7.1% [+2%, +12%] | yes |
| q66 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +7.7% [+2%, +16%] | yes |
| q97 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +7.8% [+1%, +10%] | yes |
| q53 | change-7030720e7a32b1fe04278d5d718a85/default | +9.6% [+1%, +15%] | yes |
| q03 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +15.2% [+6%, +29%] | yes |

22 significant changes in total (12 faster, 10 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-7030720e7a32b1fe04278d5d718a85/default | -64.5% [-65%, -63%] | yes |
| q57 | change-7030720e7a32b1fe04278d5d718a85/default | -61.6% [-64%, -60%] | yes |
| q14 | change-7030720e7a32b1fe04278d5d718a85/default | -54.5% [-55%, -54%] | yes |
| q44 | change-7030720e7a32b1fe04278d5d718a85/default | -47.9% [-48%, -47%] | yes |
| q01 | change-7030720e7a32b1fe04278d5d718a85/default | -27.8% [-39%, -7%] | yes |
| q93 | change-7030720e7a32b1fe04278d5d718a85/default | -11.0% [-12%, -9%] | yes |
| q93 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | -8.8% [-11%, -7%] | yes |
| q23 | change-7030720e7a32b1fe04278d5d718a85/default | -8.2% [-10%, -7%] | yes |
| q83 | change-7030720e7a32b1fe04278d5d718a85/default | -6.6% [-18%, -3%] | yes |
| q51 | change-7030720e7a32b1fe04278d5d718a85/default | +5.3% [+1%, +8%] | yes |
| q03 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +6.3% [+2%, +25%] | yes |
| q97 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +6.8% [+1%, +9%] | yes |
| q54 | target2-2622ac37b0f1f0eeea8bfd3c1e038a/default | +13.3% [+2%, +25%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q47 | change-7030720e7a32b1fe04278d5d718a85/default | 401.4 MB | 133.8 MB | -66.7% | yes |
| q57 | change-7030720e7a32b1fe04278d5d718a85/default | 191.8 MB | 63.9 MB | -66.7% | yes |
| q44 | change-7030720e7a32b1fe04278d5d718a85/default | 527.0 MB | 263.5 MB | -50.0% | yes |
| q01 | change-7030720e7a32b1fe04278d5d718a85/default | 50.0 MB | 25.9 MB | -48.2% | yes |
| q14 | change-7030720e7a32b1fe04278d5d718a85/default | 2.0 GB | 1.1 GB | -43.7% | yes |
| q81 | change-7030720e7a32b1fe04278d5d718a85/default | 41.2 MB | 24.8 MB | -39.8% | yes |
| q30 | change-7030720e7a32b1fe04278d5d718a85/default | 33.8 MB | 24.6 MB | -27.2% | yes |
| q23 | change-7030720e7a32b1fe04278d5d718a85/default | 1.3 GB | 1.1 GB | -17.4% | yes |
| q83 | change-7030720e7a32b1fe04278d5d718a85/default | 39.8 MB | 33.5 MB | -15.7% | yes |
| q38 | change-7030720e7a32b1fe04278d5d718a85/default | 58.7 MB | 50.7 MB | -13.7% | yes |
| q87 | change-7030720e7a32b1fe04278d5d718a85/default | 58.7 MB | 50.7 MB | -13.7% | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
