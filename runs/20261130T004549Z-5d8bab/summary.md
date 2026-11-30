## bencholap: Trino releases every 10: 414..484

Logistics access control (bencholap) SF1, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: colab-highmem: 8x AMD EPYC 7B12, 51.0 GB · process, 0 worker(s), 40g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| trino-414/default (414) | `414` | 16.18 s | baseline | 8.88 s | baseline | 14 | 0 | 0 | 0 |
| trino-424/default (424) | `424` | 16.76 s | +2.5% | 8.95 s | -0.0% | 14 | 0 | 0 | 0 |
| trino-434/default (434) | `434` | 15.16 s | -0.6% | 9.05 s | -4.6% | 14 | 0 | 0 | 0 |
| trino-444/default (444) | `444` | 14.39 s | -9.2% | 8.14 s | -7.4% | 14 | 0 | 0 | 0 |
| trino-454/default (454) | `454` | 17.93 s | +5.1% | 16.33 s | +15.2% | 14 | 0 | 0 | 0 |
| trino-464/default (464) | `464` | 16.47 s | +2.6% | 14.34 s | +4.0% | 14 | 0 | 0 | 0 |
| trino-474/default (474) | `474` | 16.31 s | -2.9% | 12.48 s | -8.2% | 14 | 0 | 0 | 0 |
| trino-476/default (476) | `476` | 13.41 s | -10.1% | 12.89 s | -9.9% | 14 | 0 | 0 | 0 |
| trino-484/default (484) | `484` | 11.46 s | -21.0% | 11.79 s | -17.2% | 14 | 0 | 0 | 0 |

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| i03 | trino-476/default | -80.6% [-82%, -76%] | yes |
| i04 | trino-474/default | -78.5% [-82%, -76%] | yes |
| i03 | trino-484/default | -77.6% [-81%, -74%] | yes |
| i04 | trino-484/default | -76.9% [-79%, -72%] | yes |
| i04 | trino-476/default | -76.6% [-79%, -71%] | yes |
| i03 | trino-474/default | -75.1% [-80%, -72%] | yes |
| j30 | trino-454/default | +62.9% [+41%, +140%] | yes |
| j15 | trino-484/default | +64.4% [+34%, +70%] | yes |
| j05 | trino-476/default | +65.2% [+41%, +83%] | yes |
| j15 | trino-454/default | +74.2% [+33%, +82%] | yes |
| j15 | trino-476/default | +80.5% [+24%, +141%] | yes |
| j15 | trino-474/default | +93.6% [+45%, +254%] | yes |
| m05 | trino-476/default | +116.4% [+65%, +121%] | yes |
| j05 | trino-454/default | +132.0% [+100%, +153%] | yes |
| j05 | trino-464/default | +132.4% [+94%, +154%] | yes |

53 significant changes in total (32 faster, 21 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| i03 | trino-476/default | -74.1% [-81%, -62%] | yes |
| i03 | trino-474/default | -73.4% [-82%, -60%] | yes |
| i03 | trino-484/default | -73.0% [-81%, -60%] | yes |
| j05 | trino-476/default | +81.6% [+12%, +114%] | yes |
| j30 | trino-464/default | +82.1% [+72%, +108%] | yes |
| m05 | trino-476/default | +87.1% [+39%, +138%] | yes |
| j15 | trino-464/default | +93.2% [+85%, +121%] | yes |
| j15 | trino-484/default | +97.3% [+76%, +106%] | yes |
| j15 | trino-454/default | +108.2% [+83%, +116%] | yes |
| i06 | trino-474/default | +109.1% [+109%, +233%] |  |
| j30 | trino-454/default | +115.2% [+79%, +165%] | yes |
| j15 | trino-476/default | +118.5% [+57%, +217%] | yes |
| j15 | trino-474/default | +132.2% [+75%, +308%] | yes |
| j05 | trino-464/default | +175.6% [+68%, +213%] | yes |
| j05 | trino-454/default | +187.4% [+81%, +241%] | yes |

46 significant CPU time changes in total; the 15 largest are listed.

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| m05 | trino-434/default | 5.1 MB | 8.1 MB | +58.5% | yes |
| j30 | trino-434/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-444/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-454/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-464/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-474/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-476/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j30 | trino-484/default | 23.1 MB | 49.4 MB | +113.6% | yes |
| j15 | trino-434/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-444/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-454/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-464/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-474/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-476/default | 11.8 MB | 27.7 MB | +134.0% | yes |
| j15 | trino-484/default | 11.8 MB | 27.7 MB | +134.0% | yes |

**Result sets differ between configurations:** i01, i04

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

_bencholap benchmark with generated data; results are only comparable between configurations of a run._
