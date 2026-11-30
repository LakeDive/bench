# On-Prem & Air-Gapped Setup (3 Steps)

Everything runs inside your private Kubernetes + GitLab network. **You do not fork this repo**, **you do not run any manual discovery step** (cluster topology is auto-discovered automatically during every run), and **users just open a GitLab Issue** — the exact same experience as `bench.lakedive.org`.

---

## Step 1: Mirror the Runner Image Once (On a Machine with Internet)

Build the self-contained offline image (Python, `bencholap`, and `tpcgen-cli` are all baked in — zero internet needed at runtime) and push it to your internal registry:

```bash
git clone https://github.com/LakeDive/bench.git && cd bench

# (Optional: add --build-arg UV_DEFAULT_INDEX=https://nexus.internal/repository/pypi/simple)
docker build -f Dockerfile.runner -t registry.internal/lakedive/runner:v0.1.0 .
docker push registry.internal/lakedive/runner:v0.1.0
```

---

## Step 2: Create One Small GitLab Project (3 Files)

Create a new empty project in your internal GitLab (e.g. `data/lakedive-bench`) — **do not copy the whole codebase**, just add these 3 files on `main` (plus an empty `results` branch):

1. **`profiles/clusters/my-trino.yaml`** (points to your existing Trino cluster & any writable catalog):
   ```yaml
   name: my-trino
   title: Internal Trino Cluster
   status: available
   runner: k8s-runner
   cluster:
     type: external
     url: https://trino.internal:8443
     catalog: my_iceberg                 # any writable catalog (iceberg, delta, hive, ...)
     user: bench_user
     password_env: TRINO_PASSWORD
     staging_uri: s3://bench-bucket/raw  # optional: for 100% hosted-identical Parquet loading
     staging_catalog: hive_raw           # optional: Hive/raw catalog paired with staging_uri
   resources: {}
   scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100]}
   max_targets: 1
   ```
2. **`.gitlab-ci.yml`** — copy from this repo and set `LAKEDIVE_RUNNER_IMAGE: registry.internal/lakedive/runner:v0.1.0`.
3. **`.gitlab/issue_templates/benchmark.md`** — copy from this repo.

Then in **GitLab → Settings → CI/CD → Variables** (masked), add:
- `GITLAB_TOKEN` (Project Access Token with `api` + `write_repository`)
- `TRINO_PASSWORD` (Basic Auth password for `bench_user`)
- `RESULTS_REPO_URL` (`https://oauth2:${GITLAB_TOKEN}@gitlab.internal/data/lakedive-bench.git`)
- *(Optional internal CA cert)* `BENCHOLAP_CA_BUNDLE` (or `SSL_CERT_FILE`)

Finally, add a **2-minute Pipeline Schedule** (**Build → Pipeline schedules**, branch `main`).

**Done!** Now anyone opens a GitLab Issue → bot validates & comments → maintainer adds `benchmark: approved` → runs automatically (strictly 1 query at a time, auto-discovering workers/cores/version) → adds `benchmark: publish` if you want it on the site.

---

## Step 3: View the Site On-Prem (Pick One)

- **Option A — GitLab Pages (Zero extra setup):** Already included in `.gitlab-ci.yml` (`pages` job) and automatically inherits your GitLab SSO.
- **Option B — Kubernetes / OpenShift (Helm Chart):**
  ```bash
  # Build the ~20 MB static Nginx UI image and deploy with Helm
  helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \
    --namespace lakedive --create-namespace \
    --set image.repository=registry.internal/lakedive/bench-site \
    --set ingress.enabled=true \
    --set ingress.hosts[0].host=bench.internal.company.com \
    --set caBundle.openshiftInject=true   # OpenShift auto CA (or use caBundle.existingConfigMap=<name> on K8s)
  ```

---

## Upgrading Later (1 Line)
When `LakeDive/bench` releases a new version, push the new `runner:v0.2.0` image and bump the 1-line `LAKEDIVE_RUNNER_IMAGE` tag in `.gitlab-ci.yml` — **zero merge conflicts**.
