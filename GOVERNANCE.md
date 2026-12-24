# LakeDive Governance & Upstream-First Charter

LakeDive (`https://lakedive.org`) is an Apache-2.0 open-source organization dedicated to measuring and accelerating analytical query engine performance and resource efficiency.

## Core Principles

1. **Upstream-first, never a competing fork.** LakeDive exists to help upstream projects (starting with Trino and Apache Iceberg, expanding to DuckDB, Apache DataFusion, Apache Spark, and others) land real, verified performance improvements faster.
2. **Reproducible, fair measurement.** Every benchmark run uses canonical queries, shared table snapshots, isolated clusters, and deterministic answer validation.
3. **Opt-in publishing.** Benchmark runs are not published to `bench.lakedive.org` unless explicitly marked `publish: true`.
4. **Reviewed infrastructure only.** Cluster profiles, presets, variants, and access-control profiles are reviewed via pull request; untrusted request text never reaches a shell.
5. **Contact:** `maintainers@lakedive.org` · Security: `security@lakedive.org`.
