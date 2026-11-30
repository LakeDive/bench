# On-Prem & Air-Gapped Deployment Guide

LakeDive Bench runs **100% inside private or air-gapped networks** against your existing Trino clusters (using **any writable catalog**: Iceberg, Delta Lake, Hive, Hudi, etc.), stores results as pure JSON in your internal GitLab or GitHub repository, and serves the exact same React UI on-prem.

```mermaid
flowchart LR
  subgraph AirGap["Your Private / Air-Gapped Network"]
    Reg[("Internal Container Registry\n- lakedive-runner:latest\n- lakedive-bench-site:latest\n- custom trino images")]
    Trino[("Existing Trino Cluster\n(Basic Auth · Any Writable Catalog)")]
    Runner["GitLab Runner / Self-Hosted Runner\n1. bencholap discover\n2. bencholap external (1 query at a time)\n3. push result.json"]
    Git[("Internal GitLab / GitHub\n(results branch · JSON only)")]
    UI["On-Prem LakeDive Bench UI\n(GitLab Pages OR Helm Chart / Nginx)"]

    Reg --> Runner
    Reg --> UI
    Runner <--> Trino
    Runner --> Git
    Git -->|"data build + vite build"| UI
  end
```

---

## Step 1: Prepare Offline Images (One-Time, On a Connected Machine)

Build the two self-contained images and push them to your internal registry (`registry.internal`):

```bash
# 1. Offline benchmark runner (Python + uv + all locked dependencies baked in)
docker build -f Dockerfile.runner -t registry.internal/lakedive/runner:latest .
docker push registry.internal/lakedive/runner:latest

# 2. (Optional) Custom Trino images you want to benchmark
# Push them to registry.internal/trino/trino:<tag> and reference them as:
#   image:registry.internal/trino/trino:<tag>
```

> **Zero S3 required for TPC-H / TPC-DS:** As long as your Trino cluster has Trino's built-in `tpch` / `tpcds` catalogs enabled, `bencholap external` loads data directly inside Trino via `CREATE TABLE <catalog>.<schema>.<table> AS SELECT * FROM tpch.sf10.<table>`. For pre-loaded schemas (or non-TPC suites), pass `--no-load --schema <name>`.

---

## Step 2: Test Connectivity & Auto-Discover Your Cluster

`bencholap discover` automatically detects Trino version, active workers, connector type, optional JMX vCPUs/JVM heap, and whether other queries are running:

```bash
export TRINO_PASSWORD="your-basic-auth-password"

uv run bencholap discover \
  --host https://trino.internal:8443 \
  --catalog my_iceberg \
  --user bench_user
```
*(Add `--insecure` only if using an internal self-signed TLS certificate.)*

---

## Step 3: Run Benchmarks (CLI, GitLab CI, or Reviewed Profile)

### Option A — Direct CLI (with Remote Git Publish)
```bash
export TRINO_PASSWORD="your-basic-auth-password"

uv run bencholap external \
  --host https://trino.internal:8443 \
  --catalog my_iceberg \
  --user bench_user \
  -b tpch --sf 10 \
  --variants src/bencholap/profiles/variants/dynamic-filtering.yaml \
  --description "Compare dynamic filtering on staging cluster" \
  --results-repo git@gitlab.internal:data/lakedive-bench.git \
  --publish
```
Queries always run **strictly one at a time** (alternating variants across rounds).

### Option B — On-Prem GitLab CI + GitLab Pages (Zero Extra Infra)
1. Mirror this repository to your internal GitLab instance.
2. In **GitLab → Settings → CI/CD → Variables**, set (masked):
   - `TRINO_HOST` (e.g. `https://trino.internal:8443`)
   - `TRINO_CATALOG` (e.g. `my_iceberg`)
   - `TRINO_USER` and `TRINO_PASSWORD`
   - `RESULTS_REPO_URL` (e.g. `https://oauth2:<project-token>@gitlab.internal/data/lakedive-bench.git`)
3. For air-gapped runners, update the `image:` in `.gitlab-ci.yml` to `registry.internal/lakedive/runner:latest`.
4. Trigger **Build → Pipelines → Run pipeline** (or use `.gitlab/issue_templates/benchmark.md`).
5. The included `pages` job in `.gitlab-ci.yml` automatically builds pure JSON + the React app and publishes the site on **GitLab Pages** (inheriting your company's GitLab SSO!).

### Option C — Named Cluster Profile (For Issue / Workflow Dropdowns)
Copy [src/bencholap/profiles/clusters/external-example.yaml](../src/bencholap/profiles/clusters/external-example.yaml) to e.g. `prod-staging.yaml`, set `status: available`, fill in `runner`, `url`, `catalog`, `user`, and `password_env: TRINO_PASSWORD`, and run `uv run bencholap profiles check`.

---

## Step 4: Deploy the Bench UI on Kubernetes / OpenShift (Helm Chart)

If you don't use GitLab Pages, deploy the included Helm chart (`deploy/helm/lakedive-bench/`):

```bash
# 1. Build pure JSON indexes from your results branch into web/bench/public
uv run bencholap data build --results ./results-branch --out web/bench/public --repo myorg/lakedive-bench

# 2. Build & push the ~20 MB Nginx static UI container
docker build -t registry.internal/lakedive/bench-site:latest web/bench
docker push registry.internal/lakedive/bench-site:latest

# 3. Deploy with Helm
helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \
  --namespace lakedive --create-namespace \
  --set image.repository=registry.internal/lakedive/bench-site \
  --set image.tag=latest \
  --set ingress.enabled=true \
  --set ingress.hosts[0].host=bench.internal.company.com
```

Everything is static HTML/JS/CSS + JSON — ~20 MB RAM, zero database, zero external internet calls.
