## ldbench: Trino PR 22827 subquery cache (query-scoped): TPC-DS SF10 CTE-reuse queries

Testing: trinodb/trino#22827 (subquery cache & friends 2) at its own base, cache enabled and scoped to one query (no reuse across benchmark repetitions), on the TPC-DS CTE-reuse queries. For comparison with share-common-fragments.

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (2 warmup, 4 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-edaf2aaf6204121abb716d6299f058/default (467-SNAPSHOT) | `github:trinodb/trino@edaf2aaf6204121abb716d6299f0587cf9564c0b` | 104.60 s | baseline | 265.07 s | baseline | 17 | 1 | 0 | 0 |
| change-51cfe868aa35dae82cdcbf0961dc37/default (467-SNAPSHOT) | `github:shohamyamin/trino@51cfe868aa35dae82cdcbf0961dc37eca56e8474` | 105.04 s | -0.5% | 244.42 s | -10.5% | 17 | 1 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@edaf2aaf620`):

- **change** `shohamyamin/trino@51cfe868aa3`: 14 commit(s)
  1. Rename DriverFactory to OperatorDriverFactory (`fc0303fd3f8`)
  1. Introduce DriverFactory interface (`cccdd092ed2`)
  1. Add optional split parameter to DriverFactory#createDriver (`86a5f4004bd`)
  1. Add ChooseAlternativeNode and alternative execution (`a0770c25982`)
  1. Add getUnenforcedPredicate and prunePredicate methods (`3269c027856`)
  1. Add CacheManager SPI and MemoryCacheManager implementation (`afc85b00dd2`)
  1. Intorduce cache table, split and column id (`99c1672c585`)
  1. Simplify LocalExecutionPlanContext#addDriverFactory (`92ed41a8574`)
  1. Allow to register same dynamic filter id multiple times (`a1400348f22`)
  1. Introduce CanonicalSubplanExtractor (`60c7d086702`)
  1. Implement subquery cache for Hive/Iceberg/Delta (`2d02062071f`)
  1. Add cache split scheduling (`e078c2443ef`)
  1. Enable subquery cache by default (experiment) (`28c66227e4f`)
  1. Scope subquery cache to one query (experiment) (`51cfe868aa3`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q31 | change-51cfe868aa35dae82cdcbf0961dc37/default | -52.6% [-56%, -49%] | yes |
| q74 | change-51cfe868aa35dae82cdcbf0961dc37/default | -33.8% [-38%, -29%] | yes |
| q04 | change-51cfe868aa35dae82cdcbf0961dc37/default | -13.6% [-18%, -8%] | yes |
| q24 | change-51cfe868aa35dae82cdcbf0961dc37/default | +9.9% [+6%, +16%] | yes |
| q59 | change-51cfe868aa35dae82cdcbf0961dc37/default | +10.3% [+5%, +15%] | yes |
| q64 | change-51cfe868aa35dae82cdcbf0961dc37/default | +11.6% [+8%, +18%] | yes |
| q39 | change-51cfe868aa35dae82cdcbf0961dc37/default | +13.2% [+8%, +24%] | yes |
| q75 | change-51cfe868aa35dae82cdcbf0961dc37/default | +13.3% [+8%, +22%] | yes |
| q30 | change-51cfe868aa35dae82cdcbf0961dc37/default | +15.0% [+5%, +27%] | yes |
| q95 | change-51cfe868aa35dae82cdcbf0961dc37/default | +41.3% [+27%, +54%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q31 | change-51cfe868aa35dae82cdcbf0961dc37/default | -72.7% [-74%, -71%] | yes |
| q74 | change-51cfe868aa35dae82cdcbf0961dc37/default | -44.3% [-49%, -43%] | yes |
| q04 | change-51cfe868aa35dae82cdcbf0961dc37/default | -15.4% [-17%, -14%] | yes |
| q11 | change-51cfe868aa35dae82cdcbf0961dc37/default | -9.5% [-12%, -6%] | yes |
| q57 | change-51cfe868aa35dae82cdcbf0961dc37/default | -6.5% [-9%, -4%] | yes |
| q14 | change-51cfe868aa35dae82cdcbf0961dc37/default | -5.4% [-10%, -2%] | yes |
| q47 | change-51cfe868aa35dae82cdcbf0961dc37/default | -5.3% [-9%, -2%] | yes |
| q95 | change-51cfe868aa35dae82cdcbf0961dc37/default | +33.0% [+31%, +35%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q31 | change-51cfe868aa35dae82cdcbf0961dc37/default | 410.8 MB | 113.7 MB | -72.3% | yes |
| q74 | change-51cfe868aa35dae82cdcbf0961dc37/default | 284.3 MB | 143.3 MB | -49.6% | yes |
| q47 | change-51cfe868aa35dae82cdcbf0961dc37/default | 401.4 MB | 301.7 MB | -24.8% | yes |
| q14 | change-51cfe868aa35dae82cdcbf0961dc37/default | 2.0 GB | 1.6 GB | -21.6% | yes |
| q57 | change-51cfe868aa35dae82cdcbf0961dc37/default | 191.8 MB | 150.7 MB | -21.4% | yes |
| q04 | change-51cfe868aa35dae82cdcbf0961dc37/default | 1.3 GB | 992.1 MB | -20.9% | yes |
| q11 | change-51cfe868aa35dae82cdcbf0961dc37/default | 431.4 MB | 369.7 MB | -14.3% | yes |
| q75 | change-51cfe868aa35dae82cdcbf0961dc37/default | 753.2 MB | 673.7 MB | -10.5% | yes |
| q95 | change-51cfe868aa35dae82cdcbf0961dc37/default | 88.8 MB | 206.9 MB | +133.1% | yes |

**Failures:**

- q23 on baseline-edaf2aaf6204121abb716d6299f058/default: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 9.16MB, Top Consumers: {HashAggregatio
- q23 on change-51cfe868aa35dae82cdcbf0961dc37/default: error TrinoQueryError(type=INSUFFICIENT_RESOURCES, name=EXCEEDED_LOCAL_MEMORY_LIMIT, message="Query exceeded per-node memory limit of 2.40GB [Allocated: 2.40GB, Delta: 2.76MB, Top Consumers: {HashAggregatio

**Result sets differ between configurations:** q04, q11, q31, q74, q75

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
