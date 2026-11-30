# On-Prem & Air-Gapped Guide (Kubernetes + GitLab)

This guide shows how to run **LakeDive Bench** 100% inside a private/air-gapped Kubernetes + GitLab environment with:
- **Exact same Issue-driven UX** as GitHub (`open issue` → bot validates → maintainer adds `benchmark: approved` + optional `benchmark: publish`).
- **Zero-conflict upstream updates** — you never fork `LakeDive/bench`; your private GitLab repo only holds 4 config files + your `results` branch, and upgrading is a **1-line image tag bump**.
- **100% identical benchmark datasets** (`tpcgen-cli`, `hiergen`, `loggen`, `clickbench`) against your existing Trino cluster & any writable catalog.

```mermaid
flowchart LR
  subgraph K8s["On-Prem Kubernetes Cluster (Air-Gapped)"]
    Trino[("Existing Trino Cluster\n(Basic Auth · Any Catalog)")]
    Runner["GitLab K8s Runner\n(lakedive/runner:vX.Y)\nBENCHOLAP_PROFILES_DIR=./profiles"]
    UI["LakeDive Bench UI\n(Helm Chart · ~20 MB Nginx)"]
    MCP["LakeDive MCP Server\n(GitLab SSO · Optional)"]
  end

  GitLab[("Internal GitLab\n- 4 config files\n- Issues (benchmark)\n- results branch (JSON)")]
  Reg[("Internal Registry\nlakedive/runner:vX.Y\nlakedive/bench-site:vX.Y\nlakedive/mcp:vX.Y")]

  Reg --> Runner
  Reg --> UI
  Reg --> MCP
  GitLab <-->|"1-min schedule:\nbencholap gitlab-issue poll"| Runner
  Runner <-->|"1 query at a time"| Trino
  Runner -->|"if benchmark: publish"| GitLab
  GitLab -->|"data build + Helm"| UI
  MCP <-->|"GitLab OAuth SSO"| GitLab
```

---

## Step 1: Mirror Images to Your Internal Registry (One-Time, Connected Machine)

Everything (Python, `uv`, locked dependencies, `tpcgen-cli`) is baked into the image so **runtime requires zero internet and zero PyPI/npm access** (`UV_OFFLINE=1`). If you build behind a corporate proxy/Nexus/Artifactory, pass the optional registry build args:

```bash
# 1. Offline runner (Python + uv + bencholap + tpcgen-cli baked in, UV_OFFLINE=1)
docker build -f Dockerfile.runner \
  --build-arg UV_DEFAULT_INDEX=https://nexus.internal/repository/pypi-group/simple \
  -t registry.internal/lakedive/runner:v0.1.0 .
docker push registry.internal/lakedive/runner:v0.1.0

# 2. (Optional) On-prem MCP server with GitLab SSO
docker build \
  --build-arg NPM_REGISTRY=https://nexus.internal/repository/npm-group/ \
  -t registry.internal/lakedive/mcp:v0.1.0 mcp/
docker push registry.internal/lakedive/mcp:v0.1.0
```

### Custom Internal CA Certificates (OpenShift, Kubernetes, CLI)
- **CLI / GitLab Runner env vars:** Set `BENCHOLAP_CA_BUNDLE=/path/to/ca.crt` (or standard `REQUESTS_CA_BUNDLE` / `SSL_CERT_FILE` / `GIT_SSL_CAINFO`). Both `bencholap external`, `bencholap discover`, and `bencholap gitlab-issue` automatically trust it for Trino and GitLab HTTPS.
- **OpenShift (zero manual cert copying):** Pass `--set caBundle.openshiftInject=true` to Helm — creates a ConfigMap labeled `config.openshift.io/inject-trusted-cabundle: "true"` so OpenShift automatically injects the cluster CA bundle.
- **Kubernetes (regular ConfigMap or `cert-manager/trust-manager`):** Pass `--set caBundle.existingConfigMap=my-ca-configmap --set caBundle.key=ca.crt` to mount any existing ConfigMap into `NODE_EXTRA_CA_CERTS` / `SSL_CERT_FILE`.

---

## Step 2: Create Your Tiny On-Prem GitLab Repo (Never Fork!)

Create a private GitLab project (e.g. `data/lakedive-onprem`) with **only 4 files** + an empty `results` branch:

1. **`profiles/clusters/prod-staging.yaml`** (loaded automatically via `BENCHOLAP_PROFILES_DIR=./profiles`):
   ```yaml
   name: prod-staging
   title: On-prem Trino staging cluster
   status: available
   runner: k8s-runner
   cluster:
     type: external
     url: https://trino.internal:8443
     catalog: my_iceberg                 # any writable catalog (iceberg, delta, hive, etc.)
     user: bench_user
     password_env: TRINO_PASSWORD
     staging_uri: s3://bench-bucket/raw  # enables 100% hosted-identical Parquet loading
     staging_catalog: hive_raw           # catalog used to CTAS Parquet -> my_iceberg
   resources: {}
   scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100], hierarchy: [1], logistics: [1, 10]}
   max_targets: 1
   ```
   *(If you don't set `staging_uri`, TPC-H/TPC-DS fall back to Trino's built-in `tpch`/`tpcds` catalogs, or set `no_load: true` for pre-loaded schemas.)*
2. **`.gitlab/issue_templates/benchmark.md`** — copy from this repo.
3. **`.gitlab-ci.yml`** — copy from this repo and set `LAKEDIVE_RUNNER_IMAGE: registry.internal/lakedive/runner:v0.1.0`.
4. **Orphan `results` branch** (`runs/.gitkeep`).

---

## Step 3: Enable Issue-Driven Benchmarking in GitLab (2 Minutes)

1. In **GitLab → Settings → CI/CD → Variables** (masked):
   - `GITLAB_TOKEN` (Project Access Token with `api` + `write_repository` scopes)
   - `TRINO_PASSWORD` (Basic Auth password for your Trino user)
   - `RESULTS_REPO_URL` (`https://oauth2:${GITLAB_TOKEN}@gitlab.internal/data/lakedive-onprem.git`)
   - `BENCH_SITE_URL` (`https://bench.internal.company.com`)
2. Create labels in GitLab: `benchmark`, `benchmark: approved`, `benchmark: publish`, `benchmark: running`, `benchmark: done`, `benchmark: failed`, `benchmark: invalid`.
3. Create a **GitLab Pipeline Schedule** (**Build → Pipeline schedules → New schedule**, cron `*/2 * * * *`, branch `main`).

Now anyone on your team simply **opens a GitLab Issue** using the `benchmark` template — the bot validates it, comments the exact plan, runs it strictly **one query at a time** once a maintainer adds **`benchmark: approved`**, posts the results back to the issue, and publishes to the site **only** if a maintainer also adds **`benchmark: publish`**.

---

## Step 4: Deploy the LakeDive Bench UI on Kubernetes (Helm Chart)

```bash
# Build JSON indexes from your `results` branch + build the ~20 MB Nginx UI container
bencholap data build --results ./results-branch --out web/bench/public --repo data/lakedive-onprem
docker build -t registry.internal/lakedive/bench-site:v0.1.0 web/bench
docker push registry.internal/lakedive/bench-site:v0.1.0

# Deploy to Kubernetes with our included Helm chart
helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \
  --namespace lakedive --create-namespace \
  --set image.repository=registry.internal/lakedive/bench-site \
  --set image.tag=v0.1.0 \
  --set ingress.enabled=true \
  --set ingress.hosts[0].host=bench.internal.company.com
```
*(Or use GitLab Pages directly via the `pages` job in `.gitlab-ci.yml` for built-in GitLab SSO!)*

---

## Step 5: Upgrading from Upstream (`LakeDive/bench`) — Zero Conflicts!

Whenever `LakeDive/bench` ships new benchmarks, queries, or UI improvements:
1. Build/mirror the new image tag (`registry.internal/lakedive/runner:v0.2.0`).
2. Bump the **single line** `LAKEDIVE_RUNNER_IMAGE` in your on-prem `.gitlab-ci.yml`.

Your private cluster profiles (`profiles/`), issue templates, and `results` branch are untouched — **zero merge conflicts, ever**.
