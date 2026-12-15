# On-prem setup (GitLab)

Run LakeDive Bench inside your network against your own Trino clusters. People open a GitLab issue, a maintainer
approves it, your GitLab Runner measures the cluster, and the results appear on your own site and MCP server.

You never fork or build this repository. You use three pre-built images and keep a small repository of your own.

- No internet in your network? Do [air-gapped: move the images](airgapped.md) first, then follow this guide.
- Upgrading later: [upgrade.md](upgrade.md).
- Adding more clusters, variants or presets: [profiles.md](profiles.md).

## What runs where

| part | what it is | where it runs |
|---|---|---|
| **issue bot** | `runner` image: reads issues, runs approved benchmarks, pushes results | a scheduled job in your GitLab project |
| **results** | JSON files, one folder per run | the `results` branch of your project |
| **site** | `bench-site` image: the results website | GitLab Pages, or Kubernetes with the Helm chart |
| **MCP server** | `mcp` image: AI agents read results and open requests, with GitLab sign-in | Kubernetes with the Helm chart |

Images: `ghcr.io/lakedive/runner`, `ghcr.io/lakedive/bench-site`, `ghcr.io/lakedive/mcp`, tagged by release
(for example `v0.2.0`). Below, `registry.internal/lakedive` stands for wherever your GitLab can pull them from:
`ghcr.io/lakedive` directly, a pull-through mirror, or your private registry.

## Before you start

- A Trino cluster, a user for the benchmark, and a catalog it can write to (the benchmark tables are created there).
  TPC-H and TPC-DS tables are loaded from Trino's built-in `tpch` and `tpcds` catalogs, so the cluster needs them.
- A GitLab project for LakeDive, for example `data/lakedive-onprem`, and a GitLab Runner that can reach Trino and
  your registry.
- For the site and MCP server on Kubernetes or OpenShift: Helm 3 and a host name, for example
  `bench.internal.company.com`.

## 1. Create your internal repository

One command writes everything the project needs: your first cluster profile, the CI file and the issue template.

```bash
mkdir lakedive-onprem && cd lakedive-onprem && git init -b main

docker run --rm -v "$PWD":/work -w /work registry.internal/lakedive/runner:v0.2.0 init-onprem \
  --provider gitlab \
  --registry registry.internal/lakedive \
  --version v0.2.0 \
  --profile my-trino \
  --host https://trino.internal:8443 \
  --catalog iceberg \
  --user ldbench
```

You get:

```
lakedive-onprem/
  .gitlab-ci.yml                         the issue bot and the site jobs (same file as in this repository)
  .gitlab/issue_templates/benchmark.md   the request form
  profiles/clusters/my-trino.yaml        your Trino cluster (more clusters: profiles.md)
```

Push it:

```bash
git add . && git commit -m "LakeDive Bench on-prem"
git remote add origin https://gitlab.internal/data/lakedive-onprem.git
git push -u origin main
```

The bot creates the `results` branch with the first run.

## 2. Add the CI/CD variables

In the project: **Settings → CI/CD → Variables**, all masked.

| variable | value |
|---|---|
| `GITLAB_TOKEN` | a project access token, role Developer, scopes `api` and `write_repository` |
| `TRINO_PASSWORD` | the password of the Trino user in your profile (one variable per user: [profiles.md](profiles.md#several-trino-users)) |
| `RESULTS_REPO_URL` | `https://oauth2:<GITLAB_TOKEN>@gitlab.internal/data/lakedive-onprem.git` |
| `BENCH_SITE_URL` | `https://bench.internal.company.com` (links in the bot's comments) |
| `LDBENCH_CA_BUNDLE` | optional: path of your internal CA bundle, when Trino or GitLab use internal TLS |
| `LDBENCH_PROGRESS_SERVER` | optional: `https://bench.internal.company.com`, live progress in the MCP server (step 5) |

## 3. Add the schedules

**Build → Pipeline schedules**, target branch `main`:

| schedule | interval | variables |
|---|---|---|
| issue bot | `*/2 * * * *` | none |
| site (step 5) | `*/15 * * * *` | `LAKEDIVE_JOB` = `site` |

## 4. Try it

1. Open an issue with the **benchmark** template. The bot comments what will run within two minutes.
2. A project member with Developer access or more adds the label `benchmark: approved`. The run starts on your
   Trino cluster, one query at a time.
3. The bot posts the summary and a share link in the issue and closes it.
4. Add `benchmark: publish` to list the run on your site as well.

The benchmark measures the Trino version the cluster runs (target `external`). Replay of the cluster's own queries
and load tests are set in the profile ([profiles.md](profiles.md), [how-to](how-to.md#load-tests-and-workload-replay)).

## 5. The site and the MCP server

Pick one.

### Option A: GitLab Pages (site only, no Kubernetes)

The `site` schedule from step 3 does it: `site-data` builds the site's data from the `results` branch, and `pages`
serves it with the UI from the `bench-site` image. GitLab Pages must serve the project on its own domain (unique
domain or custom domain), because the site loads its data from `/data/`.

### Option B: Kubernetes or OpenShift with Helm (site and MCP server on one host)

One Helm release runs the site at `https://bench.internal.company.com` and the MCP server at
`https://bench.internal.company.com/mcp`.

**Keep the chart and your values in your repository**, so an upgrade only replaces the chart folder:

```
lakedive-onprem/
  charts/lakedive-bench/     the chart of your LakeDive version (copied, never edited)
  values-internal.yaml       your settings (never overwritten)
```

Copy the chart of your version (in an air-gapped network it comes in the bundle, see [airgapped.md](airgapped.md)):

```bash
VERSION=v0.2.0
mkdir -p charts && rm -rf charts/lakedive-bench
curl -fsSL https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz \
  | tar xz --strip-components=3 -C charts "bench-${VERSION#v}/deploy/helm/lakedive-bench"
```

**1. The MCP sign-in.** Create a GitLab OAuth application (**Admin → Applications**, or the group's
**Settings → Applications**): redirect URI `https://bench.internal.company.com/callback`, scopes `api` and
`read_user`. Put its values in a Secret named `lakedive-mcp-secrets`:

```bash
kubectl create namespace lakedive
kubectl -n lakedive create secret generic lakedive-mcp-secrets \
  --from-literal=OAUTH_CLIENT_ID=<application id> \
  --from-literal=OAUTH_CLIENT_SECRET=<secret> \
  --from-literal=TOKEN_SECRET="$(openssl rand -hex 32)"
```

**Or with the [External Secrets Operator](https://external-secrets.io/):** skip `kubectl create secret` and let
the chart create an `ExternalSecret` that fills the same Secret from your store. Add to `values-internal.yaml`:

```yaml
mcp:
  externalSecret:
    enabled: true
    secretStoreRef: {kind: ClusterSecretStore, name: vault}    # your store
    data:
      - {secretKey: OAUTH_CLIENT_ID,     remoteRef: {key: lakedive/mcp, property: oauth_client_id}}
      - {secretKey: OAUTH_CLIENT_SECRET, remoteRef: {key: lakedive/mcp, property: oauth_client_secret}}
      - {secretKey: TOKEN_SECRET,        remoteRef: {key: lakedive/mcp, property: token_secret}}
```

Older operators serve only `external-secrets.io/v1beta1`: set `mcp.externalSecret.apiVersion` to it. The Trino
passwords are CI variables, not Kubernetes secrets: [several Trino users and Vault](profiles.md#several-trino-users).

**2. The site image with your results.** The `bench-site` image is the UI without data. Build a small image that
adds the data from the `site-data` job (step 3's `site` schedule), with the image builder your GitLab already uses
(Kaniko, Buildah, Docker), and push it, for example as `registry.internal/lakedive/bench-site-data:latest`:

```dockerfile
FROM registry.internal/lakedive/bench-site:v0.2.0
COPY site-data/ /usr/share/nginx/html/
```

**3. Your values**, `values-internal.yaml`:

```yaml
image:
  repository: registry.internal/lakedive/bench-site-data
  tag: latest
  pullPolicy: Always
ingress:
  enabled: true
  hosts:
    - host: bench.internal.company.com
      paths: [{path: /, pathType: Prefix}]
caBundle:
  openshiftInject: true          # OpenShift; on Kubernetes: existingConfigMap: <ConfigMap with your CA>
mcp:
  enabled: true
  image:
    repository: registry.internal/lakedive/mcp
    tag: v0.2.0
  provider: gitlab
  gitlabUrl: https://gitlab.internal
  gitlabProject: data/lakedive-onprem
  benchSiteUrl: https://bench.internal.company.com
  existingSecret: lakedive-mcp-secrets
  progress:
    existingClaim: ""            # a PVC name keeps live progress across pod restarts
```

**4. Install:**

```bash
helm upgrade --install lakedive-bench charts/lakedive-bench -n lakedive --create-namespace -f values-internal.yaml
```

Then set the CI variable `LDBENCH_PROGRESS_SERVER` to `https://bench.internal.company.com` for live progress, and
point agents at `https://bench.internal.company.com/mcp` ([mcp/README.md](../mcp/README.md)). When GitLab's
external URL differs from `gitlabUrl`, also set `mcp.gitlabOidcIssuer`. All chart settings:
[values.yaml](../deploy/helm/lakedive-bench/values.yaml).

## GitHub Enterprise instead of GitLab

`init-onprem --provider github` writes a workflow (`.github/workflows/benchmark.yml`) for a self-hosted runner with
the label `onprem-runner`, started from the Actions tab. Profiles work the same way. The MCP server runs with
`mcp.provider: github`.
