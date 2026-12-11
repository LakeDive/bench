## ldbench: Final PR check: unalias dead mappings (pr/unalias-output-mappings) vs upstream-9416c94

Hierarchy (TPC-DS based, derived) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 190.27 s | baseline | 71.36 s | baseline | 20 | 0 | 0 | 0 |
| change-5ef2a20d3eadb32369cc74b413a320/default (485-SNAPSHOT) | `github:shohamyamin/trino@5ef2a20d3eadb32369cc74b413a320b8d80f3491` | 168.96 s | -11.9% | 71.39 s | +0.5% | 20 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/unalias-output-mappings` (`shohamyamin/trino@5ef2a20d3ea`): 1 commit(s)
  1. Prune dead mappings in UnaliasSymbolReferences (`5ef2a20d3ea`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q17 | change-5ef2a20d3eadb32369cc74b413a320/default | -19.7% [-25%, -17%] |  |
| q12 | change-5ef2a20d3eadb32369cc74b413a320/default | -19.0% [-26%, -13%] |  |
| q13 | change-5ef2a20d3eadb32369cc74b413a320/default | -17.1% [-21%, -8%] |  |
| q14 | change-5ef2a20d3eadb32369cc74b413a320/default | -16.3% [-22%, -11%] |  |
| q02 | change-5ef2a20d3eadb32369cc74b413a320/default | -12.8% [-16%, -4%] |  |
| q18 | change-5ef2a20d3eadb32369cc74b413a320/default | -12.7% [-16%, -6%] |  |
| q16 | change-5ef2a20d3eadb32369cc74b413a320/default | -12.3% [-17%, -2%] |  |
| q20 | change-5ef2a20d3eadb32369cc74b413a320/default | -11.7% [-21%, -3%] |  |
| q03 | change-5ef2a20d3eadb32369cc74b413a320/default | -11.6% [-16%, -6%] |  |
| q11 | change-5ef2a20d3eadb32369cc74b413a320/default | -11.2% [-22%, -3%] |  |
| q10 | change-5ef2a20d3eadb32369cc74b413a320/default | -9.9% [-17%, -4%] |  |
| q15 | change-5ef2a20d3eadb32369cc74b413a320/default | -9.2% [-16%, -5%] |  |
| q09 | change-5ef2a20d3eadb32369cc74b413a320/default | -8.8% [-13%, -6%] |  |
| q08 | change-5ef2a20d3eadb32369cc74b413a320/default | -8.5% [-16%, -4%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q18 | change-5ef2a20d3eadb32369cc74b413a320/default | +5.9% [+1%, +13%] |  |

**Result sets differ between configurations:** q02

_Results are derived from TPC-DS (base tables) and are not comparable to published TPC-DS results._
