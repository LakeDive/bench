## ldbench: Final PR check: dependent grouping keys (pr/groupby-dependent-keys) vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x INTEL(R) XEON(R) PLATINUM 8573C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 35.05 s | baseline | 89.10 s | baseline | 43 | 0 | 0 | 0 |
| change-3588c7d1b65d4ce86fd490e969c1d3/default (485-SNAPSHOT) | `github:shohamyamin/trino@3588c7d1b65d4ce86fd490e969c1d3e6e25150e9` | 34.41 s | -1.7% | 88.40 s | -1.1% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/groupby-dependent-keys` (`shohamyamin/trino@3588c7d1b65`): 1 commit(s)
  1. Remove grouping keys determined by other keys (`3588c7d1b65`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q35 | change-3588c7d1b65d4ce86fd490e969c1d3/default | -32.1% [-35%, -27%] | yes |
| q34 | change-3588c7d1b65d4ce86fd490e969c1d3/default | -6.9% [-9%, -5%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q35 | change-3588c7d1b65d4ce86fd490e969c1d3/default | -39.5% [-41%, -38%] | yes |

**Result sets differ between configurations:** q03, q17, q21, q24, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
