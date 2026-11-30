## bencholap: Trino releases every 10: 414..484

ClickBench (derived) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x AMD EPYC 7B12, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 11.10 s | baseline | 19.32 s | baseline | 43 | 0 | 0 | 0 |
| trino-424/default (424) | `424` | 10.22 s | -7.2% | 15.63 s | -10.4% | 43 | 0 | 0 | 0 |
| trino-434/default (434) | `434` | 10.52 s | -4.3% | 17.00 s | -10.3% | 43 | 0 | 0 | 0 |
| trino-444/default (444) | `444` | 9.99 s | -10.4% | 16.90 s | -13.1% | 43 | 0 | 0 | 0 |
| trino-454/default (454) | `454` | 11.36 s | -5.3% | 19.19 s | -7.3% | 43 | 0 | 0 | 0 |
| trino-464/default (464) | `464` | 9.84 s | -10.9% | 15.99 s | -15.0% | 43 | 0 | 0 | 0 |
| trino-474/default (474) | `474` | 8.78 s | -19.8% | 14.16 s | -20.8% | 43 | 0 | 0 | 0 |
| trino-476/default (476) | `476` | 9.33 s | -15.8% | 14.82 s | -21.4% | 43 | 0 | 0 | 0 |
| trino-484/default (484) | `484` | 8.42 s | -22.9% | 12.46 s | -28.8% | 43 | 0 | 0 | 0 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q21 | trino-474/default | -66.1% [-77%, -48%] | yes |
| q21 | trino-484/default | -64.2% [-75%, -59%] | yes |
| q21 | trino-454/default | -61.6% [-74%, -56%] | yes |
| q21 | trino-464/default | -60.8% [-74%, -27%] | yes |
| q22 | trino-484/default | -59.8% [-63%, -54%] | yes |
| q21 | trino-444/default | -59.2% [-70%, -43%] | yes |
| q21 | trino-476/default | -59.1% [-73%, -44%] | yes |
| q22 | trino-476/default | -58.4% [-60%, -47%] | yes |
| q20 | trino-474/default | -57.6% [-62%, -55%] | yes |
| q20 | trino-476/default | -56.1% [-60%, -53%] | yes |
| q22 | trino-464/default | -55.1% [-57%, -51%] | yes |
| q11 | trino-454/default | +63.2% [+46%, +75%] | yes |
| q33 | trino-434/default | +77.4% [+62%, +100%] | yes |
| q31 | trino-454/default | +80.3% [+45%, +105%] | yes |
| q29 | trino-454/default | +122.2% [+51%, +143%] | yes |

157 significant changes in total (134 faster, 23 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q00 | trino-444/default | -85.1% [-88%, -77%] | yes |
| q21 | trino-484/default | -84.0% [-90%, -82%] | yes |
| q00 | trino-464/default | -83.9% [-88%, -81%] | yes |
| q00 | trino-474/default | -83.9% [-87%, -78%] | yes |
| q21 | trino-474/default | -83.9% [-90%, -63%] | yes |
| q21 | trino-464/default | -82.5% [-90%, -57%] | yes |
| q22 | trino-484/default | -82.1% [-84%, -79%] | yes |
| q00 | trino-476/default | -81.6% [-85%, -78%] | yes |
| q35 | trino-484/default | -80.5% [-83%, -33%] | yes |
| q01 | trino-454/default | +93.0% [+64%, +165%] | yes |
| q33 | trino-434/default | +93.2% [+85%, +106%] | yes |
| q30 | trino-454/default | +111.9% [+67%, +160%] | yes |
| q31 | trino-454/default | +182.2% [+115%, +237%] | yes |
| q29 | trino-454/default | +196.5% [+97%, +210%] | yes |
| q11 | trino-454/default | +228.3% [+181%, +234%] | yes |

167 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q01 | trino-434/default | 410.0 kB | 3.8 MB | +832.0% |  |
| q01 | trino-444/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q01 | trino-454/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q01 | trino-464/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q01 | trino-474/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q01 | trino-476/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q01 | trino-484/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q07 | trino-434/default | 410.0 kB | 3.8 MB | +832.0% | yes |
| q06 | trino-434/default | 394.2 kB | 3.8 MB | +865.3% |  |
| q06 | trino-444/default | 394.2 kB | 3.8 MB | +865.3% | yes |
| q06 | trino-454/default | 394.2 kB | 3.8 MB | +865.3% | yes |
| q06 | trino-464/default | 394.2 kB | 3.8 MB | +865.3% | yes |
| q06 | trino-474/default | 394.2 kB | 3.8 MB | +865.3% | yes |
| q06 | trino-476/default | 394.2 kB | 3.8 MB | +865.3% | yes |
| q06 | trino-484/default | 394.2 kB | 3.8 MB | +865.3% | yes |

**Result sets differ between configurations:** q10, q11, q17, q18, q22, q23, q24, q30, q31, q32, q35, q38, q39, q40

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

_Results are derived from ClickBench and are not comparable to published ClickBench results._
