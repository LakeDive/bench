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
| [**GitHub and Cloudflare**](#github-and-cloudflare) | a private GitHub repository and a domain on Cloudflare | site behind your Cloudflare login, no issue bot, AI agents that read the results |

The first three use GitLab, and so do the steps from here to [Good to know](#good-to-know). With GitHub, go to
[its own section](#github-and-cloudflare).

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

## GitHub and Cloudflare

A private GitHub repository runs the benchmarks and keeps the results on its own `results` branch. After every run
it updates your site, a Cloudflare Worker in your own account that only people you allow can open. You need no fork
of this repository, and later changes of the settings need no change of a file.

**Use a release newer than v0.3.0 in the command below.** v0.3.0 accepts the same command, but writes an older
workflow that has no site.

**1. Write the files** into a clone of your private repository, and commit them:

```bash
docker run --rm -v "$PWD:/repo" ghcr.io/lakedive/bench:v0.3.0 \
  init-onprem --provider github --profile trino --host https://trino.internal:8443 --out /repo
```

That is a cluster profile and two workflows, **benchmark** and **site**. The image in them stays on that release
until you [upgrade](upgrade.md).

**2. Add a runner**: a [self-hosted runner](https://docs.github.com/en/actions/hosting-your-own-runners) with Docker
and the label `onprem-runner` that reaches your Trino. The other jobs use GitHub's own runners, which must be able
to pull the image.

**3. Set up the login** in the Cloudflare dashboard: Zero Trust → Access controls → Applications, a new self-hosted
application. Its public hostname is the address of the site, for example `bench.example.com`, with no path. Its policy
says who may sign in. Then copy the application's **Application Audience (AUD) tag**. Do this before the first
deploy: without it, there is nothing to deploy.

**4. Create a Cloudflare API token** with two permissions: *Account → Workers Scripts → Edit* on your account, and
*Zone → Workers Routes → Edit* on the site's domain only.

**5. Fill in the repository's settings** (Settings → Secrets and variables → Actions):

| name | kind | value |
|---|---|---|
| `TRINO_PASSWORD` | secret | password of the Trino user |
| `CLOUDFLARE_API_TOKEN` | secret | the token of step 4 |
| `CLOUDFLARE_ACCOUNT_ID` | variable | your account ID |
| `LAKEDIVE_SITE_NAME` | variable | name of the Worker, for example `bench-private`. A deploy replaces a Worker of that name, so pick a new one |
| `LAKEDIVE_SITE_DOMAIN` | variable | address of the site, for example `bench.example.com`: a name in a domain of that account which nothing uses yet. The deploy can replace a DNS record that has this name |
| `LAKEDIVE_ACCESS_TEAM` | variable | your team domain, for example `example.cloudflareaccess.com` |
| `LAKEDIVE_ACCESS_AUD` | variable | the AUD tag of step 3 |

Without `LAKEDIVE_SITE_DOMAIN` the benchmarks still run and publish to the `results` branch, just without a site.

**6. Start the site workflow** (Actions → **site** → Run workflow) and open the address: Cloudflare asks for the
login, then the site shows no runs yet. **Actions → benchmark → Run workflow** adds the first one.

### Connect AI agents

The site has a read-only [MCP server](ai-agents.md) at `https://bench.example.com/mcp`, with the same login as its pages.
Cloudflare Access signs the agent's user in. LakeDive adds no key, no GitHub token and no user list for it.

1. Zero Trust → Access controls → Applications → the application of the site → Advanced settings: turn on
   [**Managed OAuth**](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/).
2. In its settings, allow localhost and loopback clients for agents on people's machines. For an agent that runs
   elsewhere, add exactly the redirect address its vendor documents.
3. `claude mcp add --transport http lakedive https://bench.example.com/mcp`, or another client of [that page](ai-agents.md).

Access applies the policy of the site again each time the agent's token is renewed (every 15 minutes by default),
and the Worker checks the login on every call. Without Managed OAuth agents cannot connect, and nothing else changes.

Agents compare runs, plans and profiles. They cannot start a run, on purpose: that needs a person's GitHub login.
This follows Cloudflare's documentation and is tested against the Worker on a local machine. It was not yet tried with a real
Access application.

### How the site stays private

- The Worker checks every request before it reads any file: pages, scripts, data and profiles alike. It checks the
  signature, issuer, audience and expiry of the token that Cloudflare Access adds. That includes `/mcp`.
- That holds on every address. The `workers.dev` and preview addresses are switched off, and would refuse too.
- Flame graphs are web pages that a run produced. They open in a sandbox and cannot read the rest of the site.
- When the login is missing or set up wrongly, the site refuses everybody. A missing setting stops the deploy.
- After each deploy the workflow asks for the site's data without a login and fails if it gets any.
- Both workflows stop when the repository is public. Its results would be public with it.
- The job that measures gets neither the token that writes to the repository nor the Cloudflare token.

The name of the site is not secret: like that of every HTTPS site, it appears in public certificate logs.

Everyone who can read the repository can read the results. The Access policy decides who can read the site, so let it name
the same people. With [GitHub as the login method](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/github/)
it can name the GitHub team that has access to the repository. Neither the site nor its MCP server asks GitHub again:
someone you remove keeps access until their session ends, or until you revoke it in Zero Trust.

### Not there yet

- **AI agents that start runs**: they only read.
- **The request form and the issue bot**: runs start from the Actions tab. The site's request page links there.
- **Machines in the cloud**: the benchmark runs on a cluster you already have.
- **Files over 25 MiB**: Cloudflare takes no larger file. The site workflow then stops and names the file. The
  site stays as it was, and the results are safe on the `results` branch. The free Workers plan also takes at most
  20,000 files per site.

## What the install did

Every way with GitLab runs the same `setup` step. It only adds what is missing and never changes files you edited:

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
