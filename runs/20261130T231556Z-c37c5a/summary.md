## ldbench: Final PR check: share common fragments, recursive (pr/share-common-fragments) vs upstream-9416c94

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 166.93 s | baseline | 61.77 s | baseline | 20 | 0 | 0 | 0 |
| change-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 79.74 s | -50.5% | 27.03 s | -56.1% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/share-common-fragments` (`shohamyamin/trino@6842ddd2bbd`): 3 commit(s)
  1. Support several consumers in output buffers (`768338f0e1e`)
  1. Schedule fragments that have several consumers (`1ee5cfb538d`)
  1. Share identical fragments between consumers (`6842ddd2bbd`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -69.6% [-71%, -68%] | yes |
| q08 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -68.3% [-70%, -67%] | yes |
| q04 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -67.3% [-69%, -65%] | yes |
| q20 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -66.0% [-67%, -64%] | yes |
| q15 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -62.0% [-64%, -61%] | yes |
| q16 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -58.5% [-62%, -56%] | yes |
| q09 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -57.1% [-62%, -56%] | yes |
| q19 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -54.7% [-57%, -47%] | yes |
| q01 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -54.2% [-59%, -44%] | yes |
| q11 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -54.2% [-57%, -49%] | yes |
| q10 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -53.7% [-57%, -50%] | yes |
| q05 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -52.4% [-55%, -51%] | yes |
| q13 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -46.4% [-49%, -45%] | yes |
| q06 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -45.2% [-50%, -34%] | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -44.3% [-47%, -42%] | yes |

19 significant changes in total (19 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q07 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -81.7% [-82%, -81%] | yes |
| q08 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -79.7% [-80%, -78%] | yes |
| q04 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -79.4% [-81%, -75%] | yes |
| q10 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -66.1% [-68%, -65%] | yes |
| q11 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -65.3% [-69%, -59%] | yes |
| q16 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -64.9% [-66%, -64%] | yes |
| q01 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -63.6% [-67%, -49%] | yes |
| q20 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -60.7% [-62%, -59%] | yes |
| q05 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -59.6% [-62%, -56%] | yes |
| q13 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -56.7% [-60%, -53%] | yes |
| q06 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -53.5% [-56%, -48%] | yes |
| q09 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -50.5% [-52%, -49%] | yes |
| q17 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -47.3% [-51%, -44%] | yes |
| q15 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -46.6% [-49%, -45%] | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | -43.1% [-46%, -40%] | yes |

19 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q07 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 224.1 MB | 79.8 MB | -64.4% | yes |
| q10 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 111.2 MB | 42.7 MB | -61.6% | yes |
| q15 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 115.9 MB | 46.2 MB | -60.1% | yes |
| q08 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 224.1 MB | 89.9 MB | -59.9% | yes |
| q06 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 50.9 MB | 21.0 MB | -58.7% | yes |
| q11 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 107.5 MB | 44.8 MB | -58.4% | yes |
| q13 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 114.8 MB | 51.3 MB | -55.3% | yes |
| q01 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 121.5 MB | 58.1 MB | -52.2% | yes |
| q20 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 154.4 MB | 82.6 MB | -46.5% | yes |
| q04 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 48.4 MB | 27.2 MB | -43.8% | yes |
| q14 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 180.2 MB | 114.2 MB | -36.7% | yes |
| q17 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 106.7 MB | 68.2 MB | -36.0% | yes |
| q16 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 28.9 MB | 19.0 MB | -34.0% | yes |
| q18 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 102.0 MB | 74.0 MB | -27.5% | yes |
| q05 | change-6842ddd2bbde1ba026b3ce3e12c450/default | 31.4 MB | 23.8 MB | -24.1% | yes |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
