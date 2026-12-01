## ldbench: Final PR check: columnar filter shape cache, SF1 (pr/columnar-filter-shape-cache) vs upstream-9416c94

TPC-DS (derived) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6973P-C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 38.33 s | baseline | 47.77 s | baseline | 99 | 0 | 0 | 97 |
| change-1dc7cbd04788fb9046507dc9877668/default (485-SNAPSHOT) | `github:shohamyamin/trino@1dc7cbd04788fb9046507dc9877668822646215c` | 37.56 s | -2.5% | 46.64 s | -3.8% | 99 | 0 | 0 | 97 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/columnar-filter-shape-cache` (`shohamyamin/trino@1dc7cbd0478`): 1 commit(s)
  1. Share columnar filter classes across constants (`1dc7cbd0478`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q55 | change-1dc7cbd04788fb9046507dc9877668/default | -13.4% [-21%, -5%] | yes |
| q60 | change-1dc7cbd04788fb9046507dc9877668/default | -12.2% [-18%, -6%] | yes |
| q91 | change-1dc7cbd04788fb9046507dc9877668/default | -11.7% [-19%, -1%] | yes |
| q33 | change-1dc7cbd04788fb9046507dc9877668/default | -11.4% [-17%, -7%] | yes |
| q29 | change-1dc7cbd04788fb9046507dc9877668/default | -9.9% [-16%, -2%] | yes |
| q77 | change-1dc7cbd04788fb9046507dc9877668/default | -9.4% [-16%, -5%] | yes |
| q10 | change-1dc7cbd04788fb9046507dc9877668/default | -8.1% [-15%, -1%] | yes |
| q92 | change-1dc7cbd04788fb9046507dc9877668/default | -6.7% [-12%, -0%] | yes |
| q12 | change-1dc7cbd04788fb9046507dc9877668/default | -6.7% [-16%, -1%] | yes |
| q25 | change-1dc7cbd04788fb9046507dc9877668/default | -5.6% [-13%, -3%] | yes |
| q07 | change-1dc7cbd04788fb9046507dc9877668/default | +9.1% [+1%, +14%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q32 | change-1dc7cbd04788fb9046507dc9877668/default | -18.7% [-30%, -5%] | yes |
| q55 | change-1dc7cbd04788fb9046507dc9877668/default | -17.8% [-33%, -4%] | yes |
| q29 | change-1dc7cbd04788fb9046507dc9877668/default | -17.3% [-28%, -5%] | yes |
| q12 | change-1dc7cbd04788fb9046507dc9877668/default | -17.2% [-22%, -8%] | yes |
| q10 | change-1dc7cbd04788fb9046507dc9877668/default | -15.5% [-23%, -6%] | yes |
| q33 | change-1dc7cbd04788fb9046507dc9877668/default | -14.8% [-21%, -6%] | yes |
| q77 | change-1dc7cbd04788fb9046507dc9877668/default | -14.0% [-21%, -7%] | yes |
| q92 | change-1dc7cbd04788fb9046507dc9877668/default | -13.5% [-17%, -8%] | yes |
| q60 | change-1dc7cbd04788fb9046507dc9877668/default | -11.8% [-18%, -2%] | yes |
| q56 | change-1dc7cbd04788fb9046507dc9877668/default | -11.2% [-19%, -5%] | yes |
| q91 | change-1dc7cbd04788fb9046507dc9877668/default | -11.1% [-15%, -3%] | yes |
| q37 | change-1dc7cbd04788fb9046507dc9877668/default | -11.0% [-15%, -3%] | yes |
| q88 | change-1dc7cbd04788fb9046507dc9877668/default | -10.2% [-15%, -2%] | yes |
| q03 | change-1dc7cbd04788fb9046507dc9877668/default | -10.2% [-21%, -0%] | yes |
| q82 | change-1dc7cbd04788fb9046507dc9877668/default | -10.1% [-14%, -7%] | yes |

23 significant CPU time changes in total; the 15 largest are listed.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
