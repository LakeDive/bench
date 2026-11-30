## bencholap: Trino releases every 10: 414..484

TPC-H (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x AMD EPYC 7B12, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 60.00 s | baseline | 288.95 s | baseline | 22 | 0 | 0 | 0 |
| trino-424/default (424) | `424` | 61.96 s | +2.8% | 297.40 s | +2.8% | 22 | 0 | 0 | 0 |
| trino-434/default (434) | `434` | 60.34 s | +1.1% | 290.22 s | +1.2% | 22 | 0 | 0 | 0 |
| trino-444/default (444) | `444` | 59.66 s | -0.2% | 290.94 s | +1.9% | 22 | 0 | 0 | 0 |
| trino-454/default (454) | `454` | 61.98 s | +1.4% | 285.16 s | -3.1% | 22 | 0 | 0 | 0 |
| trino-464/default (464) | `464` | 58.09 s | -7.0% | 262.93 s | -13.7% | 22 | 0 | 0 | 0 |
| trino-474/default (474) | `474` | 48.64 s | -21.7% | 221.99 s | -29.6% | 22 | 0 | 0 | 0 |
| trino-476/default (476) | `476` | 49.96 s | -20.0% | 222.34 s | -31.3% | 22 | 0 | 0 | 0 |
| trino-484/default (484) | `484` | 48.59 s | -22.5% | 211.36 s | -33.6% | 22 | 0 | 0 | 0 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q20 | trino-484/default | -56.9% [-59%, -51%] | yes |
| q20 | trino-476/default | -56.2% [-58%, -52%] | yes |
| q12 | trino-476/default | -48.5% [-52%, -40%] | yes |
| q20 | trino-474/default | -44.6% [-46%, -41%] | yes |
| q12 | trino-474/default | -43.2% [-46%, -39%] | yes |
| q12 | trino-484/default | -40.3% [-44%, -38%] | yes |
| q07 | trino-484/default | -38.5% [-41%, -30%] | yes |
| q12 | trino-454/default | -38.4% [-44%, -31%] | yes |
| q12 | trino-464/default | -36.6% [-40%, -28%] | yes |
| q19 | trino-476/default | -36.5% [-38%, -28%] | yes |
| q11 | trino-474/default | -35.9% [-43%, -18%] | yes |
| q11 | trino-484/default | -34.9% [-43%, -17%] | yes |
| q19 | trino-484/default | -33.9% [-37%, -27%] | yes |
| q08 | trino-476/default | -32.5% [-38%, -22%] | yes |
| q22 | trino-454/default | +88.9% [+25%, +116%] | yes |

79 significant changes in total (62 faster, 17 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q20 | trino-484/default | -77.8% [-79%, -73%] | yes |
| q20 | trino-476/default | -77.5% [-79%, -77%] | yes |
| q20 | trino-474/default | -64.6% [-67%, -64%] | yes |
| q12 | trino-476/default | -60.1% [-62%, -59%] | yes |
| q12 | trino-484/default | -59.8% [-61%, -60%] | yes |
| q11 | trino-474/default | -55.2% [-57%, -52%] | yes |
| q11 | trino-476/default | -54.8% [-56%, -54%] | yes |
| q12 | trino-474/default | -52.8% [-55%, -52%] | yes |
| q11 | trino-484/default | -52.7% [-57%, -51%] | yes |
| q12 | trino-464/default | -50.5% [-52%, -47%] | yes |
| q08 | trino-476/default | -50.3% [-51%, -48%] | yes |
| q12 | trino-454/default | -50.3% [-52%, -41%] | yes |
| q07 | trino-476/default | -48.1% [-49%, -36%] | yes |
| q08 | trino-474/default | -48.1% [-50%, -31%] | yes |
| q22 | trino-454/default | +72.0% [+29%, +141%] | yes |

105 significant CPU time changes in total; the 15 largest are listed.

**Result sets differ between configurations:** q11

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
