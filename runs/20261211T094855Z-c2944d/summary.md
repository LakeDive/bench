## ldbench: Final PR check: Iceberg metadata aggregates (pr/iceberg-metadata-aggregates) vs upstream-9416c94

ClickBench (derived) SF10, layout `unpartitioned, sorted`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default/unpartitioned (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 34.99 s | baseline | 85.18 s | baseline | 43 | 0 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/default/sorted (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 46.98 s | +64.6% | 111.16 s | +89.8% | 43 | 0 | 0 | 0 |
| change-eeea950c06eaa1854090db864dd8a7/default/unpartitioned (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 34.42 s | -4.1% | 84.08 s | +1.0% | 43 | 0 | 0 | 0 |
| change-eeea950c06eaa1854090db864dd8a7/default/sorted (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 45.43 s | +50.8% | 108.47 s | +84.2% | 43 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/iceberg-metadata-aggregates` (`shohamyamin/trino@eeea950c06e`): 3 commit(s)
  1. Allow connectors to answer global aggregations (`f5fab4a19b4`)
  1. Answer Iceberg count, min, max from file metrics (`31a6fc65236`)
  1. Document Iceberg aggregation pushdown (`eeea950c06e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q25 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +138.5% [+112%, +187%] | yes |
| q02 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +144.4% [+122%, +170%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +156.3% [+100%, +198%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +158.6% [+125%, +184%] | yes |
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +164.3% [+115%, +209%] | yes |
| q07 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +165.3% [+131%, +181%] | yes |
| q10 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +170.2% [+111%, +208%] | yes |
| q11 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +195.8% [+147%, +242%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +222.4% [+186%, +305%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +224.2% [+185%, +269%] | yes |
| q19 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +225.2% [+183%, +317%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +235.1% [+175%, +251%] | yes |
| q03 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +245.9% [+185%, +264%] | yes |
| q01 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +274.4% [+218%, +340%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +286.7% [+236%, +366%] | yes |

77 significant changes in total (8 faster, 69 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q41 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +181.1% [+168%, +187%] | yes |
| q25 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +183.1% [+178%, +189%] | yes |
| q11 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +291.9% [+257%, +311%] | yes |
| q10 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +294.0% [+190%, +314%] | yes |
| q10 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +297.1% [+192%, +319%] | yes |
| q11 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +302.0% [+263%, +321%] | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +423.5% [+376%, +439%] | yes |
| q07 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +502.9% [+399%, +539%] | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +511.9% [+405%, +542%] | yes |
| q03 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +584.6% [+406%, +653%] | yes |
| q03 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +609.8% [+423%, +635%] | yes |
| q01 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +700.0% [+500%, +788%] | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +737.8% [+527%, +838%] | yes |
| q19 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | +772.1% [+740%, +814%] | yes |
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | +781.2% [+752%, +823%] | yes |

85 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q19 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 17.8 MB | 56.7 MB | +219.6% | yes |
| q19 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 17.8 MB | 56.7 MB | +219.6% | yes |
| q35 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 13.7 MB | 45.2 MB | +229.7% | yes |
| q35 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 13.7 MB | 45.2 MB | +229.7% | yes |
| q09 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 24.0 MB | 93.5 MB | +289.3% | yes |
| q09 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 24.0 MB | 93.5 MB | +289.3% | yes |
| q29 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 2.7 MB | 34.6 MB | +1200.2% | yes |
| q29 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 2.7 MB | 34.6 MB | +1200.2% | yes |
| q02 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 3.0 MB | 70.7 MB | +2265.0% | yes |
| q02 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 3.0 MB | 70.7 MB | +2265.0% | yes |
| q01 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 620.7 kB | 32.7 MB | +5160.7% | yes |
| q01 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 620.7 kB | 32.7 MB | +5160.7% | yes |
| q07 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 620.7 kB | 32.7 MB | +5160.7% | yes |
| q07 | change-eeea950c06eaa1854090db864dd8a7/default/sorted | 620.7 kB | 32.7 MB | +5160.7% | yes |
| q06 | baseline-9416c945ebc47ccf026557e5455c57/default/sorted | 459.4 kB | 32.5 MB | +6974.3% | yes |

**Result sets differ between configurations:** q03, q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

_Results are derived from ClickBench and are not comparable to published ClickBench results._
