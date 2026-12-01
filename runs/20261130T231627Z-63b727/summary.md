## ldbench: Final PR check: share common fragments (pr/share-common-fragments) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 203.52 s | baseline | 548.34 s | baseline | 99 | 0 | 0 | 0 |
| change-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 180.12 s | -5.2% | 473.25 s | -4.1% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/share-common-fragments` (`shohamyamin/trino@6842ddd2bbd`): 3 commit(s)
  1. Support several consumers in output buffers (`768338f0e1e`)
  1. Schedule fragments that have several consumers (`1ee5cfb538d`)
  1. Share identical fragments between consumers (`6842ddd2bbd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -62.1% [-63%, -61%] | yes |
| q57 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -60.5% [-61%, -59%] | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -53.5% [-54%, -52%] | yes |
| q44 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -44.1% [-47%, -42%] | yes |
| q27 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -12.0% [-19%, -6%] | yes |
| q23 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -11.4% [-13%, -9%] | yes |
| q66 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -10.0% [-15%, -1%] | yes |
| q21 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -9.9% [-19%, -0%] | yes |
| q28 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -9.5% [-12%, -7%] | yes |
| q24 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -8.1% [-14%, -1%] | yes |
| q97 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -7.7% [-15%, -0%] | yes |
| q56 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -7.7% [-14%, -2%] | yes |
| q68 | change-6842ddd2bbde1ba026b3ce3e12c450/default | +7.2% [+2%, +14%] | yes |
| q46 | change-6842ddd2bbde1ba026b3ce3e12c450/default | +7.3% [+1%, +13%] | yes |
| q34 | change-6842ddd2bbde1ba026b3ce3e12c450/default | +20.4% [+8%, +32%] | yes |

16 significant changes in total (13 faster, 3 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -64.1% [-65%, -63%] | yes |
| q57 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -62.5% [-63%, -62%] | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -56.3% [-57%, -55%] | yes |
| q44 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -47.7% [-49%, -47%] | yes |
| q01 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -15.4% [-35%, -4%] | yes |
| q23 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -12.4% [-14%, -11%] | yes |
| q83 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -7.6% [-15%, -3%] | yes |
| q34 | change-6842ddd2bbde1ba026b3ce3e12c450/default | +20.9% [+4%, +33%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q47 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 401.7 MB | 133.9 MB | -66.7% | yes |
| q57 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 191.8 MB | 63.9 MB | -66.7% | yes |
| q44 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 527.3 MB | 263.6 MB | -50.0% | yes |
| q01 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 50.0 MB | 25.9 MB | -48.2% | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 2.0 GB | 1.1 GB | -43.9% | yes |
| q81 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 41.1 MB | 24.7 MB | -39.8% | yes |
| q30 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 33.8 MB | 24.6 MB | -27.2% | yes |
| q23 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 1.3 GB | 1.1 GB | -17.2% | yes |
| q83 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 39.7 MB | 33.5 MB | -15.7% | yes |
| q38 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 58.8 MB | 50.8 MB | -13.7% | yes |
| q87 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 58.8 MB | 50.8 MB | -13.7% | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
