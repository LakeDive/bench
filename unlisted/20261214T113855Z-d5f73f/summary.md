## ldbench: engine-cook: validated empty input proof across Logistics with OPA

Testing: Full regression check after #70. Confirm CPU for the many-empty-table query, w02 control and all Logistics queries under unchanged OPA policies. Compare fingerprints, request counts and failures.

Logistics access control (ldbench) SF1, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 33.89 s | baseline | 37.79 s | baseline | 32 | 2 | 0 | 0 |
| change-d74ad450a321a4b035824023129ce2/default (485-SNAPSHOT) | `github:shohamyamin/trino@d74ad450a321a4b035824023129ce2ddd4fff26b` | 33.10 s | -1.6% | 37.70 s | -4.9% | 32 | 2 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@7ac2725f2c9`):

- **change** `shohamyamin/trino@d74ad450a32`: 2 commit(s)
  1. Prune validated empty scans before exchange planning (`db81fc8ddc3`)
  1. Isolate Iceberg empty scan proofs from predicate inference (`d74ad450a32`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| w03 | change-d74ad450a321a4b035824023129ce2/default | -29.3% [-37%, -25%] | yes |
| j05 | change-d74ad450a321a4b035824023129ce2/default | -16.0% [-21%, -2%] |  |
| j01_simple | change-d74ad450a321a4b035824023129ce2/default | -11.4% [-25%, -1%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| w03 | change-d74ad450a321a4b035824023129ce2/default | -76.1% [-79%, -74%] | yes |

**Failures:**

- i03 on baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261214_113916_00020_65xrk)
- i03 on change-d74ad450a321a4b035824023129ce2/default: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261214_114342_00020_ey33v)
- i04 on baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261214_113922_00022_65xrk)
- i04 on change-d74ad450a321a4b035824023129ce2/default: error TrinoExternalError(type=EXTERNAL, name=GENERIC_EXTERNAL_ERROR, message="Error listing table columns for catalog iceberg: Failed to query OPA backend", query_id=20261214_114348_00022_ey33v)

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default | change-d74ad450a321a4b035824023129ce2/default |
|---|---|---|
| i01 | 11 | 11 |
| i02 | 1,043 | 1,043 |
| i05 | 1,045 | 1,045 |
| i06 | 1,024 | 1,024 |
| w01 | 1,007 | 1,007 |
| w02 | 1,007 | 1,007 |
| w03 | 3,502 | 3,502 |
| j01 | 13 | 13 |
| j05 | 56 | 56 |
| j15 | 156 | 156 |
| j30 | 305 | 305 |
| m05 | 55 | 55 |
| j01_simple | 13 | 13 |
| j01_exists | 23 | 23 |
| j01_in | 23 | 23 |
| j05_simple | 56 | 56 |
| j05_exists | 98 | 98 |
| j05_in | 98 | 98 |
| j15_simple | 156 | 156 |
| j15_exists | 278 | 278 |
| j15_in | 278 | 278 |
| j30_simple | 305 | 305 |
| j30_exists | 547 | 547 |
| j30_in | 547 | 547 |
| j05_exists_narrow | 98 | 98 |
| j05_in_narrow | 98 | 98 |
| j05_exists_wide | 98 | 98 |
| j05_in_wide | 98 | 98 |
| j05_mask | 68 | 68 |
| j05_mask_exists | 110 | 110 |
| m05_mask | 69 | 69 |
| m05_mask_exists | 111 | 111 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
