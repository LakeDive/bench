## ldbench: Final PR check: parsed footer cache + Iceberg metadata aggregates vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned, sorted`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default/unpartitioned (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 32.52 s | baseline | 81.12 s | baseline | 43 | 0 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/default/sorted (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 42.33 s | +57.1% | 102.87 s | +74.2% | 43 | 0 | 0 | 0 |
| change-efbebf2e8dcb9d592db637d84ba2a1/default/unpartitioned (485-SNAPSHOT) | `github:shohamyamin/trino@efbebf2e8dcb9d592db637d84ba2a1fc374934b5` | 32.82 s | -2.5% | 82.55 s | -2.0% | 43 | 0 | 0 | 0 |
| change-efbebf2e8dcb9d592db637d84ba2a1/default/sorted (485-SNAPSHOT) | `github:shohamyamin/trino@efbebf2e8dcb9d592db637d84ba2a1fc374934b5` | 34.18 s | +7.7% | 82.99 s | +1.7% | 43 | 0 | 0 | 0 |
| target2-eeea950c06eaa1854090db864dd8a7/default/unpartitioned (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 32.73 s | -4.0% | 82.18 s | +0.4% | 43 | 0 | 0 | 0 |
| target2-eeea950c06eaa1854090db864dd8a7/default/sorted (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 41.41 s | +44.9% | 101.53 s | +71.2% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/parquet-parsed-footer-cache` (`shohamyamin/trino@efbebf2e8dc`): 3 commit(s)
  1. Reuse parsed schema in Parquet getBlocks (`c48083b77e3`)
  1. Add cache of parsed Parquet footers (`3c49ae91e58`)
  1. Cache parsed Parquet footers in Iceberg (`efbebf2e8dc`)
- **target2** `pr/iceberg-metadata-aggregates` (`shohamyamin/trino@eeea950c06e`): 3 commit(s)
  1. Allow connectors to answer global aggregations (`f5fab4a19b4`)
  1. Answer Iceberg count, min, max from file metrics (`31a6fc65236`)
  1. Document Iceberg aggregation pushdown (`eeea950c06e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q10 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +130.4% [+109%, +157%] | yes |
| q11 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +136.6% [+113%, +160%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +137.1% [+112%, +162%] | yes |
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +144.5% [+116%, +156%] | yes |
| q07 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +145.1% [+120%, +218%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +148.9% [+123%, +218%] | yes |
| q25 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +159.6% [+142%, +170%] | yes |
| q25 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +159.6% [+143%, +168%] | yes |
| q03 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +191.3% [+164%, +215%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +194.4% [+163%, +212%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +216.8% [+140%, +244%] | yes |
| q19 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +265.2% [+183%, +374%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +266.0% [+178%, +351%] | yes |
| q01 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +270.8% [+220%, +327%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +278.8% [+224%, +323%] | yes |

122 significant changes in total (23 faster, 99 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q25 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +177.6% [+164%, +181%] | yes |
| q01 | change-efbebf2e8dcb9d592db637d84ba2a1/default/sorted | +202.1% [+172%, +223%] | yes |
| q11 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +217.1% [+189%, +224%] | yes |
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +219.3% [+190%, +226%] | yes |
| q10 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +237.6% [+189%, +246%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +239.1% [+189%, +249%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +380.1% [+367%, +400%] | yes |
| q07 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +391.7% [+356%, +459%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +404.8% [+365%, +471%] | yes |
| q03 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +441.9% [+290%, +462%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +443.4% [+289%, +465%] | yes |
| q19 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +538.5% [+513%, +562%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +549.4% [+520%, +565%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +632.6% [+577%, +684%] | yes |
| q01 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | +640.6% [+588%, +675%] | yes |

120 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 17.6 MB | 56.5 MB | +221.2% | yes |
| q35 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 13.7 MB | 45.2 MB | +230.4% | yes |
| q35 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 13.7 MB | 45.2 MB | +230.4% | yes |
| q09 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 23.9 MB | 94.6 MB | +296.1% | yes |
| q09 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 23.9 MB | 94.6 MB | +296.1% | yes |
| q02 | change-efbebf2e8dcb9d592db637d84ba2a1/default/sorted | 3.0 MB | 38.3 MB | +1185.0% | yes |
| q29 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 2.7 MB | 34.6 MB | +1198.0% | yes |
| q29 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 2.7 MB | 34.6 MB | +1198.0% | yes |
| q02 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 3.0 MB | 70.8 MB | +2276.2% | yes |
| q02 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 3.0 MB | 70.8 MB | +2276.2% | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 624.1 kB | 32.7 MB | +5134.6% | yes |
| q01 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 624.1 kB | 32.7 MB | +5134.6% | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 624.1 kB | 32.7 MB | +5134.6% | yes |
| q07 | target2-eeea950c06eaa1854090db864dd8a7/default/sorted | 624.1 kB | 32.7 MB | +5134.6% | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 459.3 kB | 32.5 MB | +6979.0% | yes |

**Result sets differ between configurations:** q03, q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
