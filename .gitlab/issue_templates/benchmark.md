### What are you testing?

<!-- Briefly describe your cluster change, Trino upgrade, or session config test -->

### Trino Cluster / Environment

- **Host:** `https://trino.internal:8443`
- **Catalog:** `iceberg`
- **Schema (optional, leave blank to auto-create):**

### Benchmark Configuration

- **Benchmark:** `tpch` *(tpch, tpcds, clickbench, hierarchy, logistics)*
- **Scale factor:** `10`
- **Queries:** `all` *(all, quick, or comma-separated ids)*
- **Variants YAML (optional):**

---
*Maintainers: trigger the `benchmark` pipeline with these parameters, and set `PUBLISH=true` only if this run should appear on the LakeDive Bench site.*
