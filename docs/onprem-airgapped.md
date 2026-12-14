# On-Prem & Air-Gapped Setup (GitLab or GitHub · Kubernetes / OpenShift)

The same requests, reports and site as lakedive.org, run inside your network: a private GitLab or GitHub
repository manages the requests (issues or the workflow form), a CI runner runs them, the results go to the
`results` branch and the bench site shows them. Nothing needs the internet once the images are mirrored.

Two ways to run Trino:

| | what ldbench does | profile |
|---|---|---|
| **an existing Trino** | runs queries on it, one at a time; loads the tables once | `cluster.type: external` |
| **a Kubernetes namespace** | deploys a fresh Trino per configuration (any release or pre-built image), plus its storage stack, OPA and resource groups | `cluster.type: kubernetes` |

The second one compares builds (release vs. your patched image), settings variants, access control and load
tests, like the hosted profiles; see [how-to.md](how-to.md), "Running on Kubernetes", for what a run does.

---

## Step 1: Mirror the images into your registry

On a machine that reaches both the internet and your registry (`docker login registry.internal` first):

```bash
# the LakeDive images: runner (CI jobs), bench site, MCP server
for img in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$img:latest
  docker tag  ghcr.io/lakedive/$img:latest registry.internal/lakedive/$img:latest
  docker push registry.internal/lakedive/$img:latest
done

# what runs inside the namespace: storage, catalog, OPA and the Trino releases you want to compare
# (the dataset loader's release is always included)
uv run ldbench images mirror --to registry.internal/mirror --trino 483,484
```

Where ldbench runs, `LDBENCH_IMAGE_REGISTRY=registry.internal/mirror` makes every default image come from there
(`registry.internal/mirror/trinodb/trino:484`, `.../chrislusf/seaweedfs:4.55`, ...); `ldbench images list`
shows what it will pull with the current settings. `latest` and release numbers are resolved from the tags of
your mirror, not from Docker Hub. In-house builds need no mirroring: push them anywhere in the registry and
use `image:registry.internal/acme/trino:484-acme1` as a target.

The runner image has no docker daemon and needs none: it reads images straight from the registry with the
login in `DOCKER_AUTH_CONFIG` (or `~/.docker/config.json`) and the CA in `LDBENCH_CA_BUNDLE`.
`LDBENCH_INSECURE_REGISTRIES=host:port` allows a plain-HTTP registry.

To build the runner image yourself (e.g. against a PyPI mirror), see `Dockerfile.runner`: it bakes in the locked
Python dependencies, the pinned data generator, kubectl, helm and the Trino Helm chart.

## Step 2: Grant a namespace (Kubernetes only)

A cluster admin runs, once:

```bash
deploy/kubernetes/access/grant.sh -n ldbench -d 720h --cpu 80 --memory 320Gi \
  --registry-auth registry-login.json -o ldbench.kubeconfig
```

`registry-login.json` is a docker `config.json` with the registry's login; it becomes the namespace's pull
secret `regcred`. The kubeconfig holds only a token of the namespace's service account; revoke with
`kubectl delete rolebinding ldbench-deployer -n ldbench`. The script also applies Pod Security `baseline`, an
admission policy and a NetworkPolicy (see [how-to.md](how-to.md), "Granting access"); with a CI runner inside the
cluster add `--allow-from-namespace <runner namespace>` and use `access: service` in the profile. On OpenShift set `pod_security_context: none` in the
profile so the restricted SCC assigns the user IDs.

## Step 3: Create your private repo (1 command)

Run `init-onprem` in an empty directory; it writes the cluster profile, the CI configuration and the issue
template for **GitLab** or **GitHub** (never fork LakeDive/bench):

```bash
mkdir lakedive-onprem && cd lakedive-onprem && git init

# a Kubernetes namespace
docker run --rm -v "$PWD":/work -w /work registry.internal/lakedive/runner:latest init-onprem \
  --provider gitlab --profile onprem-k8s --kubernetes-namespace ldbench \
  --image-registry registry.internal/mirror --image registry.internal/lakedive/runner:latest

# or an existing Trino
docker run --rm -v "$PWD":/work -w /work registry.internal/lakedive/runner:latest init-onprem \
  --provider gitlab --profile my-trino --host https://trino.internal:8443 --catalog my_iceberg \
  --user bench_user --image registry.internal/lakedive/runner:latest
```

Adjust the profile under `profiles/clusters/` (workers, resources per pod, scale factors, load limits) and
review it like any other change. Push `main` (and an empty `results` branch) and add the CI secrets:

| secret | for |
|---|---|
| `GITLAB_TOKEN`, `RESULTS_REPO_URL`, `BENCH_SITE_URL` | GitLab bot: issues, results branch, links |
| `LDBENCH_KUBECONFIG` | kubernetes profiles: the file of step 2 (GitLab: variable of type File) |
| `DOCKER_AUTH_CONFIG` | the private registry's login (JSON of a docker config.json) |
| `TRINO_PASSWORD` | external profiles: the harness login |
| `LDBENCH_CA_BUNDLE` (optional) | internal CA of the registry, Trino or GitLab |

GitLab: enable a 2-minute CI schedule. GitHub: register a self-hosted runner with the label `onprem-runner`.

Now users **open an issue** (or the workflow form) → a maintainer adds `benchmark: approved` → the run starts
→ adds `benchmark: publish` if it should appear on the site.

## Step 4: Deploy the UI + MCP Server on Kubernetes (1 Helm command)

One Helm release deploys **both** the LakeDive Bench UI (`https://bench.internal.company.com`) **and** the
GitLab/GitHub-SSO MCP server (`https://bench.internal.company.com/mcp`) under the same domain and CA bundle:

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

### Live progress of running benchmarks (optional)

With the MCP server deployed, set the CI/CD variable `LDBENCH_PROGRESS_SERVER` to its URL (e.g.
`https://bench.internal.company.com`). The bot then sends live progress (percent done, query, estimated time left)
to it with a per-run token, registered with the job's GitLab OIDC token (`id_tokens:` in `.gitlab-ci.yml`, GitLab
15.7+), and `get_my_benchmark_request` / `list_my_benchmark_requests` show it. The server accepts only jobs of
`mcp.gitlabProject` on protected branches. If GitLab's external URL differs from `mcp.gitlabUrl`, set
`mcp.gitlabOidcIssuer` to it. The records are in a SQLite file in the MCP pod (no database server) on an `emptyDir`; set
`mcp.progress.existingClaim` to keep them across pod replacement. Without the variable, runs work as before and progress shows in the issue's note.

---

## What does not work air-gapped

- **Pull-request and branch targets** clone from GitHub and build with Maven: use pre-built `image:` targets.
- **ClickBench** downloads its data from the internet; TPC-H, TPC-DS, hierarchy and logistics are generated
  locally.
- **Profile mode** needs docker on the runner and `docker exec` into Trino; not on Kubernetes.
- **The feature manifest** (commit lists between GitHub targets) needs GitHub; requests still run without it.

## Testing it locally

This is how the Kubernetes path was tested without internet: a registry with a password, a kind cluster whose
Docker Hub access is cut off, and a harness with no docker daemon and no route out.

```bash
# registry with htpasswd on 127.0.0.1:5001, and its login
docker run --rm --entrypoint htpasswd httpd:2-alpine -Bbn bench s3cretpw > /tmp/airgap/auth/htpasswd
docker run -d --name airgap-registry -p 127.0.0.1:5001:5000 -v /tmp/airgap/auth:/auth -e REGISTRY_AUTH=htpasswd \
  -e REGISTRY_AUTH_HTPASSWD_REALM=airgap -e REGISTRY_AUTH_HTPASSWD_PATH=/auth/htpasswd registry:2
export DOCKER_CONFIG=/tmp/airgap/docker && docker login localhost:5001 -u bench
uv run ldbench images mirror --to localhost:5001/mirror --trino 482,484

# kind with containerd's per-registry config: localhost:5001 -> the registry, docker.io -> nowhere
kind create cluster --name airgap --kubeconfig ~/.kube/kind-airgap --config kind.yaml   # config_path patch
docker network connect kind airgap-registry
#   /etc/containerd/certs.d/localhost:5001/hosts.toml: [host."http://airgap-registry:5000"]
#   /etc/containerd/certs.d/docker.io/hosts.toml:      server = "http://127.0.0.1:9"
KUBECONFIG=~/.kube/kind-airgap deploy/kubernetes/access/grant.sh -n bench --cpu 20 --memory 32Gi \
  --registry-auth /tmp/airgap/docker/config.json -o /tmp/airgap/bench.kubeconfig

# the CI job's view: private registry only, no docker daemon, no internet
export LDBENCH_PROFILES_DIR=/tmp/airgap/repo/profiles LDBENCH_IMAGE_REGISTRY=localhost:5001/mirror
export LDBENCH_INSECURE_REGISTRIES=localhost:5001 LDBENCH_RUNTIME=process UV_OFFLINE=1
export LDBENCH_KUBECONFIG="$(cat /tmp/airgap/bench.kubeconfig)" HTTPS_PROXY=http://127.0.0.1:9 NO_PROXY=localhost,127.0.0.1
REQ_BASELINE=484 REQ_CHANGE=image:localhost:5001/acme/trino:482-acme1 REQ_PROFILE=onprem-k8s REQ_BENCHMARK=tpch \
  REQ_SCALE_FACTOR=1 REQ_PRESET=quick REQ_DESCRIPTION=test uv run ldbench request from-inputs --out req
uv run ldbench request run req/request.json -o results
```

---

## Upgrading Later (1 Line)
Pull/mirror the new image tag (`v0.2.0`) and bump the tag in `.gitlab-ci.yml` / Helm — **zero git merge conflicts, ever**.
