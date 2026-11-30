# On-Prem & Air-Gapped Setup (GitLab & GitHub · Kubernetes / OpenShift)

All LakeDive images are **pre-built and published to GHCR** (`ghcr.io/lakedive/runner`, `ghcr.io/lakedive/bench-site`, `ghcr.io/lakedive/mcp`) — you never need to build from source or fork this repo. Cluster topology is auto-discovered during every run.

---

## Step 1: Pull (or Mirror for Air-Gap) Pre-Built Images

If your cluster has internet access, use `ghcr.io/lakedive/*` directly. In an air-gapped network, mirror the 3 pre-built images once to your internal registry:

```bash
for img in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$img:latest
  docker tag  ghcr.io/lakedive/$img:latest registry.internal/lakedive/$img:latest
  docker push registry.internal/lakedive/$img:latest
done
```

---

## Step 2: Auto-Init Your Private GitLab or GitHub Repo (1 Command)

Run `init-onprem` in a fresh empty directory — it generates your cluster profile, CI workflow, and issue template automatically for **GitLab** or **GitHub** (never fork `LakeDive/bench`):

```bash
mkdir lakedive-onprem && cd lakedive-onprem && git init

docker run --rm -v "$PWD":/work -w /work ghcr.io/lakedive/runner:latest init-onprem \
  --provider gitlab \                       # or: --provider github
  --profile my-trino \
  --host https://trino.internal:8443 \
  --catalog my_iceberg \
  --user bench_user \
  --image registry.internal/lakedive/runner:latest
```

Push `main` (and an empty `results` branch) to your internal GitLab or GitHub project, add your masked CI secrets (`TRINO_PASSWORD`, `GITLAB_TOKEN`, `RESULTS_REPO_URL`, and optional `BENCHOLAP_CA_BUNDLE`), and enable a 2-minute CI schedule (GitLab) or runner label (GitHub).

Now users just **open an issue** → maintainer adds `benchmark: approved` → runs strictly **1 query at a time** → adds `benchmark: publish` if it should appear on the site.

---

## Step 3: Deploy the UI + MCP Server Together on Kubernetes (1 Helm Command)

One Helm release deploys **both** the LakeDive Bench UI (`https://bench.internal.company.com`) **and** the GitLab/GitHub-SSO MCP server (`https://bench.internal.company.com/mcp`) under the same domain and CA bundle:

```bash
helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \
  --namespace lakedive --create-namespace \
  --set image.repository=registry.internal/lakedive/bench-site \
  --set ingress.enabled=true \
  --set ingress.hosts[0].host=bench.internal.company.com \
  --set mcp.enabled=true \
  --set mcp.image.repository=registry.internal/lakedive/mcp \
  --set mcp.provider=gitlab \
  --set mcp.gitlabUrl=https://gitlab.internal \
  --set mcp.gitlabProject=data/lakedive-onprem \
  --set caBundle.openshiftInject=true   # OpenShift auto CA (or caBundle.existingConfigMap=<name> on K8s)
```

---

## Upgrading Later (1 Line)
Pull/mirror the new image tag (`v0.2.0`) and bump the tag in `.gitlab-ci.yml` / Helm — **zero git merge conflicts, ever**.
