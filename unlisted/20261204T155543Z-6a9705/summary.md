## ldbench: Trino shared fragments: collect dynamic filters on demand

Testing: Measure on-demand subtree filter collection during fragment comparison on both shared-fragment targets and the TPC-DS quick control set. Inspect planning separately from query CPU.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V45 96-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 21.17 s | baseline | 48.55 s | baseline | 12 | 0 | 0 | 0 |
| change-57b794b386f35af7fb6d07b0ddb16b/default (485-SNAPSHOT) | `github:shohamyamin/trino@57b794b386f35af7fb6d07b0ddb16b95acfe543f` | 20.25 s | -5.1% | 46.78 s | -2.7% | 12 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@57b794b386f`: 1 commit(s)
  1. Collect shared fragment filters on demand (`57b794b386f`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q42 | change-57b794b386f35af7fb6d07b0ddb16b/default | -15.5% [-31%, -3%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q95 | change-57b794b386f35af7fb6d07b0ddb16b/default | -7.0% [-17%, -1%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
