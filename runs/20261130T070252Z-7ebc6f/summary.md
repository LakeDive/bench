## bencholap: Trino releases every 10: 414..484

TPC-H (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x AMD EPYC 7B12, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 17.39 s | baseline | 28.06 s | baseline | 22 | 0 | 0 | 22 |
| trino-424/default (424) | `424` | 16.76 s | -2.1% | 25.95 s | -2.6% | 22 | 0 | 0 | 22 |
| trino-434/default (434) | `434` | 17.27 s | +2.2% | 26.66 s | -1.0% | 22 | 0 | 0 | 22 |
| trino-444/default (444) | `444` | 16.70 s | -2.3% | 27.05 s | +2.6% | 22 | 0 | 0 | 22 |
| trino-454/default (454) | `454` | 15.53 s | -10.9% | 25.71 s | -5.8% | 22 | 0 | 0 | 22 |
| trino-464/default (464) | `464` | 17.25 s | -4.2% | 28.22 s | -2.5% | 22 | 0 | 0 | 22 |
| trino-474/default (474) | `474` | 17.69 s | -1.6% | 19.81 s | -28.6% | 22 | 0 | 0 | 22 |
| trino-476/default (476) | `476` | 16.81 s | -4.6% | 18.88 s | -32.0% | 22 | 0 | 0 | 22 |
| trino-484/default (484) | `484` | 15.61 s | -12.2% | 17.73 s | -36.5% | 22 | 0 | 0 | 22 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q01 | trino-484/default | -61.0% [-63%, -60%] | yes |
| q01 | trino-476/default | -56.7% [-62%, -46%] | yes |
| q01 | trino-464/default | -55.7% [-61%, -39%] | yes |
| q01 | trino-454/default | -55.3% [-63%, -54%] | yes |
| q01 | trino-444/default | -54.2% [-63%, -52%] | yes |
| q01 | trino-474/default | -53.1% [-59%, -43%] | yes |
| q09 | trino-476/default | +54.5% [+47%, +102%] | yes |
| q13 | trino-464/default | +55.1% [+27%, +61%] | yes |
| q19 | trino-476/default | +63.5% [+56%, +69%] | yes |
| q04 | trino-464/default | +75.9% [+45%, +125%] | yes |
| q09 | trino-484/default | +85.6% [+60%, +92%] | yes |
| q19 | trino-484/default | +87.0% [+82%, +93%] | yes |
| q05 | trino-464/default | +88.8% [+81%, +103%] | yes |
| q19 | trino-474/default | +98.3% [+76%, +117%] | yes |
| q09 | trino-474/default | +102.2% [+79%, +119%] | yes |

86 significant changes in total (57 faster, 29 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q20 | trino-476/default | -73.7% [-76%, -68%] | yes |
| q20 | trino-474/default | -73.1% [-75%, -67%] | yes |
| q01 | trino-484/default | -71.7% [-74%, -71%] | yes |
| q01 | trino-476/default | -70.5% [-72%, -65%] | yes |
| q01 | trino-464/default | -69.5% [-73%, -44%] | yes |
| q01 | trino-454/default | -69.3% [-73%, -68%] | yes |
| q01 | trino-474/default | -67.1% [-69%, -61%] | yes |
| q20 | trino-484/default | -65.4% [-71%, -63%] | yes |
| q01 | trino-444/default | -65.0% [-69%, -64%] | yes |
| q01 | trino-434/default | -61.9% [-66%, -61%] | yes |
| q07 | trino-454/default | +58.4% [+17%, +78%] | yes |
| q12 | trino-434/default | +64.8% [+11%, +76%] | yes |
| q13 | trino-464/default | +67.7% [+30%, +75%] | yes |
| q05 | trino-464/default | +172.4% [+152%, +196%] | yes |
| q04 | trino-464/default | +175.7% [+74%, +201%] | yes |

105 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q02 | trino-434/default | 10.5 MB | 11.5 MB | +10.0% | yes |
| q11 | trino-434/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-444/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-454/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-464/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-474/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-476/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q11 | trino-484/default | 11.4 MB | 12.7 MB | +11.1% | yes |
| q16 | trino-434/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-444/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-454/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-464/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-474/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-476/default | 3.7 MB | 4.2 MB | +13.0% | yes |
| q16 | trino-484/default | 3.7 MB | 4.2 MB | +13.0% | yes |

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

_Results are derived from TPC-H and are not comparable to published TPC-H results._
