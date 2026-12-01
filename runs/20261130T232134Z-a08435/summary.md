## ldbench: Final PR check: share common fragments + Iceberg metadata aggregates vs upstream-9416c94

Logistics access control (ldbench) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/no-access-control (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 11.38 s | baseline | 15.41 s | baseline | 12 | 2 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/opa (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 12.47 s | +37.3% | 15.72 s | +47.4% | 30 | 4 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/opa-batched (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 11.58 s | +0.0% | 15.28 s | -1.4% | 32 | 2 | 0 | 0 |
| change-6842ddd2bbde1ba026b3ce3e12c450/no-access-control (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 11.08 s | -4.1% | 15.08 s | -7.9% | 12 | 2 | 0 | 0 |
| change-6842ddd2bbde1ba026b3ce3e12c450/opa (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 12.21 s | +32.5% | 15.45 s | +35.2% | 30 | 4 | 0 | 0 |
| change-6842ddd2bbde1ba026b3ce3e12c450/opa-batched (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 11.59 s | +4.7% | 15.38 s | +7.7% | 32 | 2 | 0 | 0 |
| target2-eeea950c06eaa1854090db864dd8a7/no-access-control (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 10.32 s | -10.3% | 15.17 s | -18.8% | 12 | 2 | 0 | 0 |
| target2-eeea950c06eaa1854090db864dd8a7/opa (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 11.61 s | +30.0% | 15.62 s | +22.0% | 30 | 4 | 0 | 0 |
| target2-eeea950c06eaa1854090db864dd8a7/opa-batched (485-SNAPSHOT) | `github:shohamyamin/trino@eeea950c06eaa1854090db864dd8a7521b36cd1b` | 10.91 s | -0.0% | 15.55 s | -6.6% | 32 | 2 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/share-common-fragments` (`shohamyamin/trino@6842ddd2bbd`): 3 commit(s)
  1. Support several consumers in output buffers (`768338f0e1e`)
  1. Schedule fragments that have several consumers (`1ee5cfb538d`)
  1. Share identical fragments between consumers (`6842ddd2bbd`)
- **target2** `pr/iceberg-metadata-aggregates` (`shohamyamin/trino@eeea950c06e`): 3 commit(s)
  1. Allow connectors to answer global aggregations (`f5fab4a19b4`)
  1. Answer Iceberg count, min, max from file metrics (`31a6fc65236`)
  1. Document Iceberg aggregation pushdown (`eeea950c06e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| w03 | target2-eeea950c06eaa1854090db864dd8a7/no-access-control | -48.4% [-52%, -35%] | yes |
| w03 | target2-eeea950c06eaa1854090db864dd8a7/opa-batched | -35.0% [-42%, -25%] | yes |
| w03 | target2-eeea950c06eaa1854090db864dd8a7/opa | -21.0% [-30%, -11%] | yes |
| w02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +24.1% [+7%, +33%] |  |
| w03 | baseline-9416c945ebc47ccf026557e5455c57/opa | +28.7% [+15%, +45%] |  |
| w03 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +29.7% [+16%, +46%] |  |
| i06 | target2-eeea950c06eaa1854090db864dd8a7/opa | +103.3% [+80%, +152%] |  |
| i06 | baseline-9416c945ebc47ccf026557e5455c57/opa | +106.6% [+68%, +137%] |  |
| i02 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +109.8% [+87%, +160%] |  |
| i06 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +110.6% [+85%, +142%] |  |
| i02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +124.0% [+103%, +188%] |  |
| i02 | target2-eeea950c06eaa1854090db864dd8a7/opa | +135.0% [+111%, +180%] |  |
| i05 | target2-eeea950c06eaa1854090db864dd8a7/opa | +153.7% [+98%, +191%] |  |
| i05 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +158.9% [+101%, +190%] |  |
| i05 | baseline-9416c945ebc47ccf026557e5455c57/opa | +164.1% [+102%, +195%] |  |

20 significant changes in total (3 faster, 17 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| w03 | target2-eeea950c06eaa1854090db864dd8a7/no-access-control | -83.0% [-85%, -80%] | yes |
| w03 | target2-eeea950c06eaa1854090db864dd8a7/opa-batched | -80.9% [-84%, -80%] | yes |
| w03 | target2-eeea950c06eaa1854090db864dd8a7/opa | -78.7% [-82%, -78%] | yes |
| i01 | target2-eeea950c06eaa1854090db864dd8a7/opa | +50.0% [+25%, +100%] |  |
| i01 | target2-eeea950c06eaa1854090db864dd8a7/opa-batched | +50.0% [+25%, +100%] |  |
| i01 | baseline-9416c945ebc47ccf026557e5455c57/opa | +75.0% [+50%, +133%] |  |
| i05 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +128.6% [+114%, +210%] |  |
| i06 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +128.6% [+113%, +200%] |  |
| i05 | target2-eeea950c06eaa1854090db864dd8a7/opa | +135.7% [+71%, +285%] |  |
| i06 | baseline-9416c945ebc47ccf026557e5455c57/opa | +142.9% [+127%, +200%] |  |
| i06 | target2-eeea950c06eaa1854090db864dd8a7/opa | +157.1% [+140%, +217%] |  |
| i05 | baseline-9416c945ebc47ccf026557e5455c57/opa | +164.3% [+100%, +267%] |  |
| i02 | change-6842ddd2bbde1ba026b3ce3e12c450/opa | +188.0% [+147%, +517%] |  |
| i02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +220.0% [+177%, +535%] |  |
| i02 | target2-eeea950c06eaa1854090db864dd8a7/opa | +232.0% [+177%, +581%] |  |

24 significant CPU time changes in total; the 15 largest are listed.

**Failures:**

- i03 on baseline-9416c945ebc47ccf026557e5455c57/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_232355_00019_r2rh6)
- i03 on change-6842ddd2bbde1ba026b3ce3e12c450/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_234717_00019_i94cb)
- i03 on target2-eeea950c06eaa1854090db864dd8a7/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261201_000838_00019_49ymk)
- i04 on baseline-9416c945ebc47ccf026557e5455c57/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_232359_00021_r2rh6)
- i04 on change-6842ddd2bbde1ba026b3ce3e12c450/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_234721_00021_i94cb)
- i04 on target2-eeea950c06eaa1854090db864dd8a7/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261201_000842_00021_49ymk)
- j15 on baseline-9416c945ebc47ccf026557e5455c57/no-access-control: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on baseline-9416c945ebc47ccf026557e5455c57/opa: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on baseline-9416c945ebc47ccf026557e5455c57/opa-batched: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on change-6842ddd2bbde1ba026b3ce3e12c450/no-access-control: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 973.72kB, Top Consumers: {HashAggregat
- j15 on change-6842ddd2bbde1ba026b3ce3e12c450/opa: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on change-6842ddd2bbde1ba026b3ce3e12c450/opa-batched: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on target2-eeea950c06eaa1854090db864dd8a7/no-access-control: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on target2-eeea950c06eaa1854090db864dd8a7/opa: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- j15 on target2-eeea950c06eaa1854090db864dd8a7/opa-batched: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 708.48kB, Top Consumers: {HashAggregat
- … 9 more in the report

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-9416c945ebc47ccf026557e5455c57/opa | baseline-9416c945ebc47ccf026557e5455c57/opa-batched | change-6842ddd2bbde1ba026b3ce3e12c450/opa | change-6842ddd2bbde1ba026b3ce3e12c450/opa-batched | target2-eeea950c06eaa1854090db864dd8a7/opa | target2-eeea950c06eaa1854090db864dd8a7/opa-batched |
|---|---|---|---|---|---|---|
| i01 | 11 | 8 | 11 | 8 | 11 | 8 |
| i02 | 1,043 | 8 | 1,043 | 8 | 1,043 | 8 |
| i03 | – | 1,042 | – | 1,042 | – | 1,042 |
| i04 | – | 1,055 | – | 1,055 | – | 1,055 |
| i05 | 1,045 | 10 | 1,045 | 10 | 1,045 | 10 |
| i06 | 1,024 | 13 | 1,024 | 13 | 1,024 | 13 |
| w01 | 1,007 | 6 | 1,007 | 6 | 1,007 | 6 |
| w02 | 1,007 | 6 | 1,007 | 6 | 1,007 | 6 |
| w03 | 3,502 | 562 | 3,502 | 562 | 3,502 | 562 |
| j01 | 13 | 6 | 13 | 6 | 13 | 6 |
| j05 | 56 | 22 | 56 | 22 | 56 | 22 |
| m05 | 55 | 22 | 55 | 22 | 55 | 22 |
| j01_simple | 13 | 6 | 13 | 6 | 13 | 6 |
| j01_exists | 23 | 10 | 23 | 10 | 23 | 10 |
| j01_in | 23 | 10 | 23 | 10 | 23 | 10 |
| j05_simple | 56 | 22 | 56 | 22 | 56 | 22 |
| j05_exists | 98 | 34 | 98 | 34 | 98 | 34 |
| j05_in | 98 | 34 | 98 | 34 | 98 | 34 |
| j15_simple | 156 | 62 | 156 | 62 | 156 | 62 |
| j15_exists | 278 | 94 | 278 | 94 | 278 | 94 |
| j15_in | 278 | 94 | 278 | 94 | 278 | 94 |
| j30_simple | 305 | 122 | 305 | 122 | 305 | 122 |
| j30_exists | 547 | 184 | 547 | 184 | 547 | 184 |
| j30_in | 547 | 184 | 547 | 184 | 547 | 184 |
| j05_exists_narrow | 98 | 34 | 98 | 34 | 98 | 34 |
| j05_in_narrow | 98 | 34 | 98 | 34 | 98 | 34 |
| j05_exists_wide | 98 | 34 | 98 | 34 | 98 | 34 |
| j05_in_wide | 98 | 34 | 98 | 34 | 98 | 34 |
| j05_mask | 68 | 34 | 68 | 34 | 68 | 34 |
| j05_mask_exists | 110 | 46 | 110 | 46 | 110 | 46 |
| m05_mask | 69 | 36 | 69 | 36 | 69 | 36 |
| m05_mask_exists | 111 | 48 | 111 | 48 | 111 | 48 |

</details>

**Result sets differ between configurations:** w02

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
