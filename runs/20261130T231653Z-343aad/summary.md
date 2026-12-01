## ldbench: Final PR check: OPA node-wide request limit (pr/opa-node-wide-request-limit) vs upstream-9416c94

Logistics access control (ldbench) SF1, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/no-access-control (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 8.05 s | baseline | 7.70 s | baseline | 14 | 0 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/opa (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 9.30 s | +38.8% | 7.83 s | +38.9% | 32 | 2 | 0 | 0 |
| baseline-9416c945ebc47ccf026557e5455c57/opa-batched (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 8.28 s | +6.1% | 7.69 s | +9.6% | 34 | 0 | 0 | 0 |
| change-e78cba7f799db3e8d5476bc4c74e96/no-access-control (485-SNAPSHOT) | `github:shohamyamin/trino@e78cba7f799db3e8d5476bc4c74e96036d55e646` | 8.17 s | +1.0% | 7.81 s | +1.8% | 14 | 0 | 0 | 0 |
| change-e78cba7f799db3e8d5476bc4c74e96/opa (485-SNAPSHOT) | `github:shohamyamin/trino@e78cba7f799db3e8d5476bc4c74e96036d55e646` | 8.86 s | +27.1% | 7.63 s | +34.0% | 34 | 0 | 0 | 0 |
| change-e78cba7f799db3e8d5476bc4c74e96/opa-batched (485-SNAPSHOT) | `github:shohamyamin/trino@e78cba7f799db3e8d5476bc4c74e96036d55e646` | 8.35 s | +7.2% | 7.64 s | +8.8% | 34 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/opa-node-wide-request-limit` (`shohamyamin/trino@e78cba7f799`): 1 commit(s)
  1. Limit in-flight OPA requests per node (`e78cba7f799`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| i03 | baseline-9416c945ebc47ccf026557e5455c57/opa-batched | +18.2% [+7%, +26%] |  |
| i05 | baseline-9416c945ebc47ccf026557e5455c57/opa-batched | +20.1% [+13%, +40%] |  |
| w03 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +21.5% [+12%, +28%] |  |
| i05 | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched | +32.0% [+23%, +40%] |  |
| w03 | baseline-9416c945ebc47ccf026557e5455c57/opa | +32.7% [+25%, +40%] |  |
| w02 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +41.8% [+26%, +52%] |  |
| w02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +54.4% [+37%, +64%] |  |
| i06 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +64.9% [+48%, +86%] |  |
| i05 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +82.2% [+62%, +91%] |  |
| i02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +122.4% [+110%, +145%] |  |
| i03 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +128.6% [+112%, +140%] |  |
| i02 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +134.0% [+122%, +148%] |  |
| i04 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +140.1% [+121%, +167%] |  |
| i06 | baseline-9416c945ebc47ccf026557e5455c57/opa | +146.4% [+117%, +166%] |  |
| i05 | baseline-9416c945ebc47ccf026557e5455c57/opa | +179.6% [+164%, +196%] |  |

29 significant changes in total (0 faster, 29 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| i05 | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched | +38.5% [+23%, +50%] |  |
| i03 | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched | +46.8% [+32%, +62%] |  |
| i04 | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched | +47.7% [+30%, +66%] |  |
| i01 | baseline-9416c945ebc47ccf026557e5455c57/opa-batched | +50.0% [+22%, +50%] |  |
| i01 | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched | +50.0% [+25%, +50%] |  |
| i01 | baseline-9416c945ebc47ccf026557e5455c57/opa | +75.0% [+50%, +75%] |  |
| i01 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +75.0% [+50%, +100%] |  |
| i06 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +114.3% [+114%, +129%] |  |
| i05 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +130.8% [+100%, +150%] |  |
| i06 | baseline-9416c945ebc47ccf026557e5455c57/opa | +157.1% [+143%, +171%] |  |
| i02 | baseline-9416c945ebc47ccf026557e5455c57/opa | +204.5% [+158%, +252%] |  |
| i05 | baseline-9416c945ebc47ccf026557e5455c57/opa | +223.1% [+186%, +250%] |  |
| i03 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +239.9% [+206%, +268%] |  |
| i04 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +283.1% [+244%, +325%] |  |
| i02 | change-e78cba7f799db3e8d5476bc4c74e96/opa | +354.5% [+277%, +400%] |  |

24 significant CPU time changes in total; the 15 largest are listed.

**Failures:**

- i03 on baseline-9416c945ebc47ccf026557e5455c57/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_231844_00021_7e2a8)
- i04 on baseline-9416c945ebc47ccf026557e5455c57/opa: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261130_231847_00023_7e2a8)

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-9416c945ebc47ccf026557e5455c57/opa | baseline-9416c945ebc47ccf026557e5455c57/opa-batched | change-e78cba7f799db3e8d5476bc4c74e96/opa | change-e78cba7f799db3e8d5476bc4c74e96/opa-batched |
|---|---|---|---|---|
| i01 | 11 | 8 | 11 | 8 |
| i02 | 1,043 | 8 | 1,043 | 8 |
| i03 | – | 1,042 | 25,304 | 1,042 |
| i04 | – | 1,055 | 25,364 | 1,055 |
| i05 | 1,045 | 10 | 1,045 | 10 |
| i06 | 1,024 | 13 | 1,024 | 13 |
| w01 | 1,007 | 6 | 1,007 | 6 |
| w02 | 1,007 | 6 | 1,007 | 6 |
| w03 | 3,502 | 562 | 3,502 | 562 |
| j01 | 13 | 6 | 13 | 6 |
| j05 | 56 | 22 | 56 | 22 |
| j15 | 156 | 62 | 156 | 62 |
| j30 | 305 | 122 | 305 | 122 |
| m05 | 55 | 22 | 55 | 22 |
| j01_simple | 13 | 6 | 13 | 6 |
| j01_exists | 23 | 10 | 23 | 10 |
| j01_in | 23 | 10 | 23 | 10 |
| j05_simple | 56 | 22 | 56 | 22 |
| j05_exists | 98 | 34 | 98 | 34 |
| j05_in | 98 | 34 | 98 | 34 |
| j15_simple | 156 | 62 | 156 | 62 |
| j15_exists | 278 | 94 | 278 | 94 |
| j15_in | 278 | 94 | 278 | 94 |
| j30_simple | 305 | 122 | 305 | 122 |
| j30_exists | 547 | 184 | 547 | 184 |
| j30_in | 547 | 184 | 547 | 184 |
| j05_exists_narrow | 98 | 34 | 98 | 34 |
| j05_in_narrow | 98 | 34 | 98 | 34 |
| j05_exists_wide | 98 | 34 | 98 | 34 |
| j05_in_wide | 98 | 34 | 98 | 34 |
| j05_mask | 68 | 34 | 68 | 34 |
| j05_mask_exists | 110 | 46 | 110 | 46 |
| m05_mask | 69 | 36 | 69 | 36 |
| m05_mask_exists | 111 | 48 | 111 | 48 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
