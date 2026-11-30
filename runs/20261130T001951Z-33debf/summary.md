## bencholap: Trino releases every 10: 414..484

TPC-DS (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x AMD EPYC 7B12, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 79.19 s | baseline | 130.99 s | baseline | 92 | 0 | 7 | 90 |
| trino-424/default (424) | `424` | 74.28 s | -2.0% | 130.77 s | -1.9% | 92 | 0 | 7 | 90 |
| trino-434/default (434) | `434` | 74.52 s | -2.0% | 126.07 s | -3.1% | 92 | 0 | 7 | 90 |
| trino-444/default (444) | `444` | 69.85 s | -5.6% | 130.97 s | +1.2% | 91 | 1 | 7 | 89 |
| trino-454/default (454) | `454` | 64.49 s | -15.1% | 125.71 s | -8.5% | 92 | 0 | 7 | 90 |
| trino-464/default (464) | `464` | 68.97 s | -15.2% | 131.71 s | -11.7% | 92 | 0 | 7 | 90 |
| trino-474/default (474) | `474` | 59.84 s | -19.7% | 72.22 s | -45.3% | 92 | 0 | 7 | 90 |
| trino-476/default (476) | `476` | 58.59 s | -22.6% | 72.53 s | -47.4% | 92 | 0 | 7 | 90 |
| trino-484/default (484) | `484` | 53.56 s | -26.4% | 77.72 s | -41.5% | 99 | 0 | 0 | 97 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q72 | trino-484/default | -79.5% [-87%, -64%] | yes |
| q73 | trino-484/default | -70.9% [-75%, -40%] | yes |
| q64 | trino-484/default | -70.6% [-71%, -68%] | yes |
| q73 | trino-476/default | -67.3% [-72%, -21%] | yes |
| q85 | trino-484/default | -66.6% [-68%, -66%] | yes |
| q73 | trino-474/default | -66.4% [-73%, -37%] | yes |
| q72 | trino-474/default | -65.9% [-78%, -37%] | yes |
| q90 | trino-474/default | +66.9% [+32%, +85%] | yes |
| q57 | trino-484/default | +67.7% [+51%, +84%] | yes |
| q57 | trino-476/default | +76.7% [+56%, +89%] | yes |
| q15 | trino-476/default | +78.7% [+53%, +93%] | yes |
| q57 | trino-474/default | +83.3% [+58%, +96%] | yes |
| q15 | trino-484/default | +87.2% [+79%, +96%] | yes |
| q14 | trino-464/default | +99.8% [+48%, +154%] | yes |
| q60 | trino-444/default | +187.4% [+180%, +193%] | yes |

432 significant changes in total (359 faster, 73 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q59 | trino-476/default | -83.2% [-85%, -76%] | yes |
| q59 | trino-474/default | -82.8% [-84%, -71%] | yes |
| q02 | trino-476/default | -81.0% [-83%, -80%] | yes |
| q02 | trino-474/default | -80.7% [-86%, -79%] | yes |
| q82 | trino-476/default | -80.4% [-83%, -77%] | yes |
| q82 | trino-474/default | -79.5% [-81%, -78%] | yes |
| q02 | trino-484/default | -78.1% [-83%, -70%] | yes |
| q95 | trino-484/default | -77.8% [-78%, -77%] | yes |
| q95 | trino-476/default | -77.2% [-78%, -70%] | yes |
| q72 | trino-474/default | -76.5% [-78%, -51%] | yes |
| q90 | trino-454/default | +78.4% [+29%, +86%] | yes |
| q12 | trino-434/default | +79.7% [+39%, +104%] | yes |
| q50 | trino-444/default | +81.0% [+62%, +100%] | yes |
| q03 | trino-424/default | +90.5% [+51%, +215%] |  |
| q60 | trino-444/default | +156.4% [+106%, +195%] | yes |

425 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q40 | trino-454/default | 8.8 MB | 11.2 MB | +26.7% | yes |
| q45 | trino-434/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-444/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-454/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-464/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-474/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-476/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q45 | trino-484/default | 6.2 MB | 8.6 MB | +37.8% | yes |
| q41 | trino-434/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-444/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-454/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-464/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-474/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-476/default | 680.5 kB | 2.2 MB | +219.1% | yes |
| q41 | trino-484/default | 680.5 kB | 2.2 MB | +219.1% | yes |

**Failures:**

- q01 on trino-444/default: error TrinoQueryError(type=INTERNAL_ERROR, name=GENERIC_INTERNAL_ERROR, message="No nodes available", query_id=20261130_004228_00010_6k2g4)
- q11 on trino-414/default: wrong_result 
- q11 on trino-424/default: wrong_result 
- q11 on trino-434/default: wrong_result 
- q11 on trino-444/default: wrong_result 
- q11 on trino-454/default: wrong_result 
- q11 on trino-464/default: wrong_result 
- q11 on trino-474/default: wrong_result 
- q11 on trino-476/default: wrong_result 
- q21 on trino-414/default: wrong_result 
- q21 on trino-424/default: wrong_result 
- q21 on trino-434/default: wrong_result 
- q21 on trino-444/default: wrong_result 
- q21 on trino-454/default: wrong_result 
- q21 on trino-464/default: wrong_result 
- … 42 more in the report

**Result sets differ between configurations:** q66, q77

<details><summary>Settings that differ between configurations</summary>

| setting | trino-414/default | trino-424/default | trino-434/default | trino-444/default | trino-454/default | trino-464/default | trino-474/default | trino-476/default | trino-484/default |
|---|---|---|---|---|---|---|---|---|---|
| `catalog / iceberg / fs.native-s3.enabled` | – | – | – | true | true | true | true | true | – |
| `catalog / iceberg / fs.s3.enabled` | – | – | – | – | – | – | – | – | true |
| `catalog / iceberg / hive.s3.aws-access-key` | *** | *** | *** | – | – | – | – | – | – |
| `catalog / iceberg / hive.s3.aws-secret-key` | *** | *** | *** | – | – | – | – | – | – |
| `catalog / iceberg / hive.s3.endpoint` | http://127.0.0.1:18333 | http://127.0.0.1:18333 | http://127.0.0.1:18333 | – | – | – | – | – | – |
| `catalog / iceberg / hive.s3.path-style-access` | true | true | true | – | – | – | – | – | – |
| `catalog / iceberg / hive.s3.ssl.enabled` | false | false | false | – | – | – | – | – | – |
| `catalog / iceberg / s3.aws-access-key` | – | – | – | *** | *** | *** | *** | *** | *** |
| `catalog / iceberg / s3.aws-secret-key` | – | – | – | *** | *** | *** | *** | *** | *** |
| `catalog / iceberg / s3.endpoint` | – | – | – | http://127.0.0.1:18333 | http://127.0.0.1:18333 | http://127.0.0.1:18333 | http://127.0.0.1:18333 | http://127.0.0.1:18333 | http://127.0.0.1:18333 |
| `catalog / iceberg / s3.path-style-access` | – | – | – | true | true | true | true | true | true |
| `catalog / iceberg / s3.region` | – | – | – | us-east-1 | us-east-1 | us-east-1 | us-east-1 | us-east-1 | us-east-1 |
| `config.properties / cache-manager.config-files` | – | – | – | – | – | – | – | – | etc/cache-manager-memory.properties |
| `config.properties / catalog.management` | – | – | – | ${ENV:CATALOG_MANAGEMENT} | ${ENV:CATALOG_MANAGEMENT} | ${ENV:CATALOG_MANAGEMENT} | ${ENV:CATALOG_MANAGEMENT} | ${ENV:CATALOG_MANAGEMENT} | ${ENV:CATALOG_MANAGEMENT} |
| `jvm.config / -Dfile.encoding` | – | – | – | – | – | – | UTF-8 | UTF-8 | – |
| `jvm.config / -Djava.security.manager` | – | – | – | – | – | allow | – | – | – |
| `jvm.config / -XX:+EnableDynamicAgentLoading` | – | – | – | set | set | set | set | set | – |
| `jvm.config / -XX:+UnlockDiagnosticVMOptions` | set | set | set | set | – | – | – | – | – |
| `jvm.config / -XX:+UseAESCTRIntrinsics` | set | set | – | – | – | – | – | – | – |
| `jvm.config / -XX:-G1UsePreventiveGC` | set | set | – | – | – | – | – | – | – |
| `jvm.config / -XX:GCLockerRetryAllocationCount` | – | – | 32 | 32 | – | – | – | – | – |

</details>

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
