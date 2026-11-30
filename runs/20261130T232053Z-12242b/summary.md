## ldbench: Final PR check: sum-plus-constant + dependent grouping keys vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 35.18 s | baseline | 84.61 s | baseline | 43 | 0 | 0 | 0 |
| change-3eea0119a27737a877e9cbbd44458b/default (485-SNAPSHOT) | `github:shohamyamin/trino@3eea0119a27737a877e9cbbd44458b8c3a6da4d1` | 33.29 s | -6.7% | 79.24 s | -8.7% | 43 | 0 | 0 | 0 |
| target2-3588c7d1b65d4ce86fd490e969c1d3/default (485-SNAPSHOT) | `github:shohamyamin/trino@3588c7d1b65d4ce86fd490e969c1d3e6e25150e9` | 35.07 s | -0.2% | 84.03 s | -0.3% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/sum-plus-constant-rewrite` (`shohamyamin/trino@3eea0119a27`): 1 commit(s)
  1. Pull constant offsets out of integer sums (`3eea0119a27`)
- **target2** `pr/groupby-dependent-keys` (`shohamyamin/trino@3588c7d1b65`): 1 commit(s)
  1. Remove grouping keys determined by other keys (`3588c7d1b65`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q29 | change-3eea0119a27737a877e9cbbd44458b/default | -89.2% [-90%, -88%] | yes |
| q35 | target2-3588c7d1b65d4ce86fd490e969c1d3/default | -37.5% [-43%, -27%] | yes |
| q40 | target2-3588c7d1b65d4ce86fd490e969c1d3/default | -19.0% [-30%, -3%] |  |
| q39 | change-3eea0119a27737a877e9cbbd44458b/default | -16.0% [-26%, -3%] |  |
| q42 | change-3eea0119a27737a877e9cbbd44458b/default | -15.1% [-24%, -1%] |  |
| q17 | change-3eea0119a27737a877e9cbbd44458b/default | -8.7% [-15%, -3%] |  |
| q02 | target2-3588c7d1b65d4ce86fd490e969c1d3/default | +9.0% [+2%, +21%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q29 | change-3eea0119a27737a877e9cbbd44458b/default | -97.4% [-98%, -97%] | yes |
| q35 | target2-3588c7d1b65d4ce86fd490e969c1d3/default | -42.7% [-46%, -41%] | yes |
| q17 | change-3eea0119a27737a877e9cbbd44458b/default | -8.3% [-12%, -1%] |  |
| q34 | target2-3588c7d1b65d4ce86fd490e969c1d3/default | -6.6% [-8%, -5%] | yes |
| q16 | change-3eea0119a27737a877e9cbbd44458b/default | -6.1% [-9%, -1%] |  |
| q33 | change-3eea0119a27737a877e9cbbd44458b/default | +6.1% [+3%, +8%] |  |

**Result sets differ between configurations:** q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
