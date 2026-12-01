## ldbench: Final PR check: columnar filter shape cache (pr/columnar-filter-shape-cache) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 306.97 s | baseline | 848.51 s | baseline | 99 | 0 | 0 | 0 |
| change-1dc7cbd04788fb9046507dc9877668/default (485-SNAPSHOT) | `github:shohamyamin/trino@1dc7cbd04788fb9046507dc9877668822646215c` | 305.44 s | -0.9% | 848.40 s | +0.4% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/columnar-filter-shape-cache` (`shohamyamin/trino@1dc7cbd0478`): 1 commit(s)
  1. Share columnar filter classes across constants (`1dc7cbd0478`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q16 | change-1dc7cbd04788fb9046507dc9877668/default | -13.7% [-23%, -1%] | yes |
| q06 | change-1dc7cbd04788fb9046507dc9877668/default | -12.1% [-20%, -1%] | yes |
| q15 | change-1dc7cbd04788fb9046507dc9877668/default | -11.5% [-24%, -0%] | yes |
| q59 | change-1dc7cbd04788fb9046507dc9877668/default | -9.6% [-15%, -1%] | yes |
| q80 | change-1dc7cbd04788fb9046507dc9877668/default | -9.5% [-13%, -5%] | yes |
| q17 | change-1dc7cbd04788fb9046507dc9877668/default | -6.9% [-10%, -2%] | yes |
| q78 | change-1dc7cbd04788fb9046507dc9877668/default | +5.1% [+3%, +10%] | yes |
| q29 | change-1dc7cbd04788fb9046507dc9877668/default | +7.3% [+2%, +14%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q88 | change-1dc7cbd04788fb9046507dc9877668/default | +5.1% [+1%, +7%] | yes |
| q78 | change-1dc7cbd04788fb9046507dc9877668/default | +5.4% [+3%, +9%] | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
