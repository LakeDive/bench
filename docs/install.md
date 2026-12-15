# Install in your network

Run LakeDive Bench next to your own Trino. People open a GitLab issue, a maintainer approves it, and the results
appear on your own site, where AI agents can read them too.

Everything ships in **one image**, `ghcr.io/lakedive/bench:v0.3.0`. It holds the benchmark runner, the site, the
MCP server for AI agents, the Helm chart and a Docker Compose file. You never fork or build this repository: the
install creates and prepares your GitLab project for you.

Pick one way to run it:

| way | you need | you get |
|---|---|---|
| [**Kubernetes (Helm)**](#kubernetes-helm) (recommended) | a cluster and Helm 3 | site and AI agents (MCP) on your domain |
| [**Docker Compose**](#docker-compose) | one machine with Docker | site and AI agents (MCP) on that machine |
| [**GitLab only**](#gitlab-only) | nothing else | site on GitLab Pages, no AI agents |

## Before you start

- **A GitLab token**: a group access token with role *Maintainer* and scope `api` (group → Settings → Access tokens).
  The install creates the project in that group if it does not exist. A project access token of an existing
  project works too.
- **Trino**: a user for the benchmark and a catalog it can write to (for example `iceberg`). TPC-H and TPC-DS
  tables are loaded from Trino's built-in `tpch` and `tpcds` catalogs, so the cluster needs them.
- **A GitLab Runner** the project can use, that can pull the image and reach Trino. The benchmarks run there.

## 1. Get the image

```bash
docker pull ghcr.io/lakedive/bench:v0.3.0
```

**Air-gapped only** (skip this with internet access): save the image, carry the file in, and push it to your
registry.

```bash
docker save ghcr.io/lakedive/bench:v0.3.0 -o lakedive-bench-v0.3.0.tar
# inside the network:
docker load -i lakedive-bench-v0.3.0.tar
docker tag ghcr.io/lakedive/bench:v0.3.0 registry.internal/lakedive/bench:v0.3.0
docker push registry.internal/lakedive/bench:v0.3.0
```

Below, use your registry's name (`registry.internal/lakedive/bench:v0.3.0`) wherever the commands say
`ghcr.io/lakedive/bench:v0.3.0`.

## Kubernetes (Helm)

**2. Take the chart out of the image:**

```bash
docker run --rm ghcr.io/lakedive/bench:v0.3.0 chart > lakedive-bench.tgz
```

**3. Write `values.yaml`:**

```yaml
url: https://bench.internal.example.com        # where people open the site

gitlab:
  url: https://gitlab.internal
  project: data/lakedive-bench                 # created if it does not exist
  token: glpat-xxxxxxxxxxxxxxxxxxxx

trino:
  url: https://trino.internal:8443
  user: ldbench

# image:
#   repository: registry.internal/lakedive/bench   # air-gapped only
```

**4. Install:**

```bash
helm install bench lakedive-bench.tgz -n lakedive --create-namespace -f values.yaml
```

**5. Add the Trino password** to the GitLab project: Settings → CI/CD → Variables, `TRINO_PASSWORD`, masked.

That's it. Open the site at your `url`, and open an issue with the **benchmark** template to try it
([how a request works](#how-a-request-works)).

Ingress class and TLS, sign-in for AI agents, an existing Secret or the External Secrets Operator, and an
internal CA are all optional settings, explained in the chart's own values file:

```bash
helm show values lakedive-bench.tgz
```

## Docker Compose

```bash
mkdir lakedive && cd lakedive
docker run --rm ghcr.io/lakedive/bench:v0.3.0 compose > compose.yaml
cat > .env <<'EOF'
GITLAB_URL=https://gitlab.internal
GITLAB_PROJECT=data/lakedive-bench
GITLAB_TOKEN=glpat-xxxxxxxxxxxxxxxxxxxx
BENCH_SITE_URL=http://bench.internal:8080
TRINO_URL=https://trino.internal:8443
TRINO_USER=ldbench
# LAKEDIVE_IMAGE=registry.internal/lakedive/bench:v0.3.0   # air-gapped only
EOF
docker compose up -d
```

Then add `TRINO_PASSWORD` to the GitLab project's CI/CD variables, as in step 5 above. The site is at
`BENCH_SITE_URL`. The other settings are listed at the top of `compose.yaml`.

## GitLab only

No Kubernetes and no server: one command prepares the project, and GitLab Pages serves the site.

```bash
docker run --rm \
  -e GITLAB_URL=https://gitlab.internal \
  -e GITLAB_PROJECT=data/lakedive-bench \
  -e GITLAB_TOKEN=glpat-xxxxxxxxxxxxxxxxxxxx \
  -e TRINO_URL=https://trino.internal:8443 \
  -e TRINO_USER=ldbench \
  ghcr.io/lakedive/bench:v0.3.0 setup --pages
```

Air-gapped: add `-e LAKEDIVE_IMAGE=registry.internal/lakedive/bench:v0.3.0`. Then add `TRINO_PASSWORD` to the
project's CI/CD variables. The site appears at the project's Pages address (Deploy → Pages) after the first site
job, within 15 minutes. GitLab Pages must be turned on in your GitLab.

## What the install did

Every way runs the same `setup` step. It only adds what is missing and never changes files you edited:

- creates the GitLab project if it does not exist
- adds `.gitlab-ci.yml`, the issue template and your first cluster profile, `profiles/clusters/trino.yaml`
- adds the labels `benchmark`, `benchmark: approved` and `benchmark: publish`
- sets the CI/CD variables `LAKEDIVE_IMAGE`, `GITLAB_TOKEN` and the site's address
- adds the pipeline schedule that runs the issue bot every 2 minutes (and, for GitLab only, the site every 15)

More clusters, more Trino users, settings variants: [adding a profile](profiles.md).

## How a request works

1. Someone opens an issue with the **benchmark** template. Within two minutes the bot comments what will run.
2. A project member with Developer access or more adds the label `benchmark: approved`. The run starts on your
   Trino cluster, one query at a time.
3. The bot posts the summary and a link in the issue and closes it.
4. Add `benchmark: publish` to list the run on the site's front page as well.

The benchmark measures the Trino version the cluster runs. Replay of the cluster's own queries and load tests are
set in the profile ([profiles.md](profiles.md), [how-to](how-to.md#load-tests-and-workload-replay)).

## Good to know

- **Internal CA.** When Trino or GitLab use certificates from your own CA, add a CI/CD variable of type *File*
  named `LDBENCH_CA_BUNDLE` with the CA bundle. For the Helm chart, also set `caBundle` in `values.yaml`.
- **No internet.** Use TPC-H, TPC-DS, hierarchy or logistics. ClickBench downloads its data from the internet.
- **Profiles that start their own Trino** (`cluster.type: docker`) also need these images in your registry, named
  in CI/CD variables: `LDBENCH_TRINO_IMAGE_REPO` (for example `registry.internal/trinodb/trino`; name releases by
  number, such as `484`), `LDBENCH_SEAWEEDFS_IMAGE`, `LDBENCH_REST_CATALOG_IMAGE` and, for access control,
  `LDBENCH_OPA_IMAGE`. Profiles of an existing cluster, which the install writes, need only this image.
- **Upgrading**: [upgrade.md](upgrade.md). It is the same few commands with the new version.
