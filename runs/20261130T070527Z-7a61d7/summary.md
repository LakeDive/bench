## bencholap: Trino releases every 10: 414..484

ClickBench (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x Intel(R) Xeon(R) CPU @ 2.20GHz, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 54.23 s | baseline | 268.07 s | baseline | 43 | 0 | 0 | 0 |
| trino-424/default (424) | `424` | 55.65 s | +1.0% | 262.11 s | -1.0% | 43 | 0 | 0 | 0 |
| trino-434/default (434) | `434` | 51.45 s | -4.6% | 255.42 s | -8.5% | 43 | 0 | 0 | 0 |
| trino-444/default (444) | `444` | 60.61 s | -1.8% | 298.27 s | -4.7% | 43 | 0 | 0 | 0 |
| trino-454/default (454) | `454` | 51.69 s | -7.6% | 255.65 s | -9.9% | 43 | 0 | 0 | 0 |
| trino-464/default (464) | `464` | 50.66 s | -11.1% | 232.66 s | -17.9% | 43 | 0 | 0 | 0 |
| trino-474/default (474) | `474` | 44.88 s | -16.5% | 210.28 s | -21.0% | 43 | 0 | 0 | 0 |
| trino-476/default (476) | `476` | 44.86 s | -18.2% | 210.62 s | -22.9% | 43 | 0 | 0 | 0 |
| trino-484/default (484) | `484` | 53.25 s | -7.9% | 228.29 s | -16.9% | 43 | 0 | 0 | 0 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q08 | trino-474/default | -49.9% [-54%, -40%] | yes |
| q20 | trino-464/default | -49.4% [-57%, -47%] | yes |
| q23 | trino-484/default | -49.2% [-51%, -47%] | yes |
| q21 | trino-484/default | -48.8% [-51%, -47%] | yes |
| q34 | trino-464/default | +51.1% [+26%, +79%] | yes |
| q16 | trino-476/default | +56.7% [+1%, +59%] | yes |
| q11 | trino-484/default | +77.9% [+67%, +123%] | yes |
| q28 | trino-444/default | +87.5% [+9%, +118%] | yes |
| q12 | trino-484/default | +89.0% [+74%, +96%] | yes |
| q22 | trino-424/default | +95.0% [+22%, +388%] |  |
| q21 | trino-424/default | +96.3% [+55%, +112%] |  |
| q17 | trino-484/default | +109.6% [+9%, +139%] | yes |
| q13 | trino-484/default | +146.6% [+107%, +199%] | yes |
| q14 | trino-484/default | +176.9% [+134%, +179%] | yes |
| q15 | trino-484/default | +200.3% [+166%, +247%] | yes |

187 significant changes in total (138 faster, 49 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q00 | trino-464/default | -87.5% [-88%, -85%] | yes |
| q00 | trino-444/default | -86.8% [-87%, -86%] | yes |
| q00 | trino-434/default | -86.0% [-89%, -84%] |  |
| q00 | trino-454/default | -86.0% [-87%, -85%] | yes |
| q00 | trino-474/default | -84.6% [-86%, -82%] | yes |
| q00 | trino-484/default | -84.6% [-86%, -84%] | yes |
| q00 | trino-476/default | -83.8% [-85%, -81%] | yes |
| q28 | trino-444/default | +66.8% [+8%, +99%] | yes |
| q10 | trino-434/default | +70.8% [+38%, +249%] | yes |
| q12 | trino-484/default | +73.1% [+58%, +78%] | yes |
| q13 | trino-484/default | +97.3% [+80%, +148%] | yes |
| q11 | trino-484/default | +98.2% [+88%, +145%] | yes |
| q10 | trino-484/default | +112.3% [+3%, +123%] | yes |
| q14 | trino-484/default | +137.0% [+129%, +141%] | yes |
| q15 | trino-484/default | +320.7% [+235%, +336%] | yes |

243 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q00 | trino-434/default | 491.5 kB | 0 B | -100.0% |  |
| q00 | trino-444/default | 491.5 kB | 0 B | -100.0% | yes |
| q00 | trino-454/default | 491.5 kB | 0 B | -100.0% | yes |
| q00 | trino-464/default | 491.5 kB | 0 B | -100.0% | yes |
| q00 | trino-474/default | 491.5 kB | 0 B | -100.0% | yes |
| q00 | trino-476/default | 491.5 kB | 0 B | -100.0% | yes |
| q00 | trino-484/default | 491.5 kB | 0 B | -100.0% | yes |

**Result sets differ between configurations:** q03, q17, q18, q21, q22, q24, q30, q31, q32, q38, q39, q40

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
