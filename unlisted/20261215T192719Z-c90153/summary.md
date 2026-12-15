## ldbench: cook-ice: reuse symbol mappings (cook-ice-owned-renaming) TPC-DS SF10 regression check vs upstream-7ac2725

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 188.96 s | baseline | 488.00 s | baseline | 99 | 0 | 0 | 0 |
| change-a22543185e5b70bd2a2f7cfa931d21/default (485-SNAPSHOT) | `github:shohamyamin/trino@a22543185e5b70bd2a2f7cfa931d21c2f1da693c` | 196.34 s | +0.9% | 507.91 s | +3.0% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-owned-renaming` (`shohamyamin/trino@a22543185e5`): 1 commit(s)
  1. Reuse symbol mappings along unary plans during reallocation (`a22543185e5`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q85 | change-a22543185e5b70bd2a2f7cfa931d21/default | -20.7% [-35%, -1%] |  |
| q88 | change-a22543185e5b70bd2a2f7cfa931d21/default | -12.7% [-24%, -1%] |  |
| q91 | change-a22543185e5b70bd2a2f7cfa931d21/default | -11.4% [-19%, -6%] |  |
| q47 | change-a22543185e5b70bd2a2f7cfa931d21/default | -11.0% [-16%, -7%] |  |
| q97 | change-a22543185e5b70bd2a2f7cfa931d21/default | -9.2% [-13%, -1%] |  |
| q46 | change-a22543185e5b70bd2a2f7cfa931d21/default | -9.1% [-14%, -2%] |  |
| q50 | change-a22543185e5b70bd2a2f7cfa931d21/default | -9.0% [-30%, -2%] |  |
| q22 | change-a22543185e5b70bd2a2f7cfa931d21/default | +8.3% [+0%, +10%] |  |
| q23 | change-a22543185e5b70bd2a2f7cfa931d21/default | +8.8% [+4%, +15%] |  |
| q75 | change-a22543185e5b70bd2a2f7cfa931d21/default | +8.9% [+5%, +16%] |  |
| q28 | change-a22543185e5b70bd2a2f7cfa931d21/default | +9.7% [+0%, +12%] |  |
| q42 | change-a22543185e5b70bd2a2f7cfa931d21/default | +10.3% [+2%, +71%] |  |
| q06 | change-a22543185e5b70bd2a2f7cfa931d21/default | +12.2% [+10%, +49%] |  |
| q29 | change-a22543185e5b70bd2a2f7cfa931d21/default | +13.3% [+5%, +32%] |  |
| q14 | change-a22543185e5b70bd2a2f7cfa931d21/default | +22.1% [+17%, +26%] |  |

20 significant changes in total (9 faster, 11 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q47 | change-a22543185e5b70bd2a2f7cfa931d21/default | -13.2% [-16%, -6%] |  |
| q64 | change-a22543185e5b70bd2a2f7cfa931d21/default | -5.9% [-27%, -3%] |  |
| q24 | change-a22543185e5b70bd2a2f7cfa931d21/default | +5.1% [+3%, +6%] |  |
| q74 | change-a22543185e5b70bd2a2f7cfa931d21/default | +5.2% [+2%, +13%] |  |
| q82 | change-a22543185e5b70bd2a2f7cfa931d21/default | +7.1% [+4%, +8%] |  |
| q67 | change-a22543185e5b70bd2a2f7cfa931d21/default | +7.9% [+3%, +8%] |  |
| q75 | change-a22543185e5b70bd2a2f7cfa931d21/default | +7.9% [+3%, +11%] |  |
| q22 | change-a22543185e5b70bd2a2f7cfa931d21/default | +8.7% [+2%, +11%] |  |
| q23 | change-a22543185e5b70bd2a2f7cfa931d21/default | +9.0% [+3%, +15%] |  |
| q76 | change-a22543185e5b70bd2a2f7cfa931d21/default | +11.0% [+3%, +18%] |  |
| q06 | change-a22543185e5b70bd2a2f7cfa931d21/default | +11.0% [+5%, +18%] |  |
| q35 | change-a22543185e5b70bd2a2f7cfa931d21/default | +11.7% [+2%, +15%] |  |
| q30 | change-a22543185e5b70bd2a2f7cfa931d21/default | +12.3% [+4%, +43%] |  |
| q14 | change-a22543185e5b70bd2a2f7cfa931d21/default | +15.6% [+14%, +19%] |  |

**Result sets differ between configurations:** q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
