## ldbench: cook-ice: Parquet schema cache (cook-ice-projection) + radix varchar DF (cook-ice-radix-domain) vs upstream-7ac2725

ClickBench (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6973P-C, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-7ac2725f2c9b4a9fc3c95f774d16d5/default (485-SNAPSHOT) | `github:trinodb/trino@7ac2725f2c9b4a9fc3c95f774d16d51b419d8373` | 13.33 s | baseline | 33.54 s | baseline | 10 | 0 | 0 | 0 |
| change-86360f275ce77cbd6b5ee031560f5f/default (485-SNAPSHOT) | `github:shohamyamin/trino@86360f275ce77cbd6b5ee031560f5f78c572ef25` | 13.09 s | -3.6% | 33.37 s | +1.0% | 10 | 0 | 0 | 0 |
| target2-6b51c35f234c8b257fb5f3872f3162/default (485-SNAPSHOT) | `github:shohamyamin/trino@6b51c35f234c8b257fb5f3872f3162a9d1fbd1c9` | 13.35 s | -2.4% | 33.91 s | +3.4% | 10 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-7ac2725` (`trinodb/trino@7ac2725f2c9`)):

- **change** `cook-ice-projection` (`shohamyamin/trino@86360f275ce`): 1 commit(s)
  1. Avoid repeated Parquet schema merges in Iceberg (`86360f275ce`)
- **target2** `cook-ice-radix-domain` (`shohamyamin/trino@6b51c35f234`): 1 commit(s)
  1. Order and probe varchar dynamic filters using raw bytes (`6b51c35f234`)

No significant per-query timing changes.

_Results are derived from ClickBench and are not comparable to published ClickBench results._
