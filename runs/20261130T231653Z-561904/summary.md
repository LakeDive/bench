## ldbench: Final PR check: merge scalar aggregations (pr/merge-scalar-aggregations) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 201.24 s | baseline | 543.58 s | baseline | 99 | 0 | 0 | 0 |
| change-67bb896256cfd1921dce42514b671f/default (485-SNAPSHOT) | `github:shohamyamin/trino@67bb896256cfd1921dce42514b671f3e7528c96a` | 194.01 s | -4.4% | 523.86 s | -4.4% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/merge-scalar-aggregations` (`shohamyamin/trino@67bb896256c`): 2 commit(s)
  1. Merge cross joined global aggregations of a table (`de822c009d1`)
  1. Merge cross joined aggregations over joins (`67bb896256c`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q88 | change-67bb896256cfd1921dce42514b671f/default | -83.3% [-84%, -79%] | yes |
| q09 | change-67bb896256cfd1921dce42514b671f/default | -57.6% [-59%, -56%] | yes |
| q28 | change-67bb896256cfd1921dce42514b671f/default | -44.4% [-46%, -39%] | yes |
| q90 | change-67bb896256cfd1921dce42514b671f/default | -31.5% [-46%, -14%] | yes |
| q16 | change-67bb896256cfd1921dce42514b671f/default | -10.1% [-18%, -1%] | yes |
| q84 | change-67bb896256cfd1921dce42514b671f/default | -6.4% [-12%, -0%] | yes |
| q95 | change-67bb896256cfd1921dce42514b671f/default | -6.2% [-10%, -0%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q88 | change-67bb896256cfd1921dce42514b671f/default | -87.0% [-88%, -86%] | yes |
| q09 | change-67bb896256cfd1921dce42514b671f/default | -51.6% [-52%, -51%] | yes |
| q28 | change-67bb896256cfd1921dce42514b671f/default | -44.9% [-46%, -43%] | yes |
| q90 | change-67bb896256cfd1921dce42514b671f/default | -43.9% [-61%, -20%] | yes |
| q30 | change-67bb896256cfd1921dce42514b671f/default | +9.1% [+1%, +31%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q88 | change-67bb896256cfd1921dce42514b671f/default | 225.6 MB | 28.2 MB | -87.5% | yes |
| q09 | change-67bb896256cfd1921dce42514b671f/default | 952.3 MB | 137.0 MB | -85.6% | yes |
| q28 | change-67bb896256cfd1921dce42514b671f/default | 960.2 MB | 160.0 MB | -83.3% | yes |
| q90 | change-67bb896256cfd1921dce42514b671f/default | 30.3 MB | 14.5 MB | -52.3% | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
