## ldbench: cook-ice: compact distinct aggregate states (cook-ice-lane-state) full TPC-DS SF10 vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x INTEL(R) XEON(R) PLATINUM 8573C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 261.99 s | baseline | 715.05 s | baseline | 99 | 0 | 0 | 0 |
| change-66534763fae0ac0f4a1f3f21c9e2cf/default (485-SNAPSHOT) | `github:shohamyamin/trino@66534763fae0ac0f4a1f3f21c9e2cf1a5039a0d1` | 259.85 s | +0.7% | 709.13 s | +0.5% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-lane-state` (`shohamyamin/trino@66534763fae`): 1 commit(s)
  1. Compact ordinary aggregate states in mixed distinct plans (`66534763fae`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q06 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | -8.9% [-15%, -5%] |  |
| q64 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | -6.7% [-10%, -2%] |  |
| q14 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | -5.3% [-8%, -2%] |  |
| q29 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +6.1% [+3%, +22%] |  |
| q97 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +8.6% [+4%, +12%] |  |
| q85 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +9.8% [+5%, +14%] |  |
| q28 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +13.6% [+10%, +17%] |  |
| q27 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +13.7% [+4%, +23%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q97 | change-66534763fae0ac0f4a1f3f21c9e2cf/default | +7.1% [+6%, +14%] |  |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
