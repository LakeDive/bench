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
| [**GitHub and Cloudflare**](#github-and-cloudflare) | a private GitHub repository and a domain on Cloudflare | site behind your Cloudflare login, runs from its request form, AI agents that read the results |
| [**Without GitHub Actions**](#without-github-actions) | a computer with Node.js and a domain on Cloudflare | the same site from runs you measured yourself, published with one command |

The first three use GitLab, and so do the steps from here to [Good to know](#good-to-know). With GitHub, or from your own
computer, go to that section.

The first four measure a Trino cluster you already run. To have ldbench deploy Trino itself, see
[Trino in a Kubernetes namespace](#trino-in-a-kubernetes-namespace).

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
For a [token](profiles.md#token-login) instead, set `trino.login: token` in the values file and add `TRINO_TOKEN`
(`TRINO_LOGIN=token` for Docker Compose and `setup`, `--login token` for `init-onprem`).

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

To publish runs from your own computer instead, see [Without GitHub Actions](#without-github-actions).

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

That is a cluster profile, the workflows **benchmark**, **request** and **site**, and the request form. The image in them stays on that release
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
| `TRINO_PASSWORD` | secret | password of the Trino user, or `TRINO_TOKEN` with its token |
| `CLOUDFLARE_API_TOKEN` | secret | the token of step 4 |
| `CLOUDFLARE_ACCOUNT_ID` | variable | your account ID |
| `LAKEDIVE_SITE_NAME` | variable | name of the Worker, for example `bench-private`. A deploy replaces a Worker of that name, so pick a new one |
| `LAKEDIVE_SITE_DOMAIN` | variable | address of the site, for example `bench.example.com`: a name in a domain of that account which nothing uses yet. The deploy can replace a DNS record that has this name |
| `LAKEDIVE_ACCESS_TEAM` | variable | your team domain, for example `example.cloudflareaccess.com` |
| `LAKEDIVE_ACCESS_AUD` | variable | the AUD tag of step 3 |

Without `LAKEDIVE_SITE_DOMAIN` the benchmarks still run and publish to the `results` branch, just without a site.

**6. Start the site workflow** (Actions → **site** → Run workflow) and open the address: Cloudflare asks for the
login, then the site shows no runs yet. **Request a run** on the site adds the first one.

### Who can start a run

People with **write access to the repository**, the same as for *Run workflow* in the Actions tab. The Cloudflare login
only lets somebody read.

1. The site's request page offers the cluster profiles of your repository, and nothing else.
2. **Open the request** goes to a prefilled issue in your repository. The site holds no GitHub token: GitHub asks for
   its own login, and submitting the issue is the request.
3. The **request** workflow asks GitHub what the author may do. With write access it checks every field, starts the
   run and comments what runs and where the results are. Without, it only answers. A label, an edit or a comment
   never starts anything.

Nobody else approves a run, and there is no limit on how many a person starts. **Actions → benchmark → Run workflow**
still works. A token of a writer that may only create
issues here can start a run too, so give no automation such a token.

If your repository has issues switched off, delete `.github/workflows/request.yml`. The site then links to the form in the
Actions tab.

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

### Temporary servers on AWS

**A template that was never run on AWS.** Without a cluster of your own, a request can start Trino servers for the time of
the run. In step 1, use `--aws` instead of `--host`:

```bash
docker run --rm -v "$PWD:/repo" ghcr.io/lakedive/bench:v0.3.0 \
  init-onprem --provider github --profile aws-trino --aws --out /repo
```

You need no runner of your own and no `TRINO_PASSWORD`. Prepare the AWS account as
[deploy/aws-ec2-k3s](../deploy/aws-ec2-k3s/README.md) says, set the variables listed at the top of `benchmark.yml`, and try
the scripts by hand with small servers. Then set `status: available` in the profile. Before that, no request can use it.

**Everybody with write access to the repository can then spend money in that account**, without a second person and as often
as they like. The number of servers and hours of one run is limited in `benchmark.yml`, not the number of runs. Only what
you allow in IAM limits the cost; a budget alarm tells you about it. A second person can approve each run only with GitHub Enterprise,
and limiting who can change the workflows in a private repository of an organization needs GitHub Team or Enterprise
([details](../deploy/aws-ec2-k3s/README.md#roles)). Use an AWS account that is used for nothing else.

A request only picks the profile. Runs wait for each other. A job of its own always removes the servers, and an hourly
workflow removes what is left.

### How the site stays private

- The Worker checks every request before it reads any file: pages, scripts, data and profiles alike. It checks the
  signature, issuer, audience and expiry of the token that Cloudflare Access adds. That includes `/mcp`.
- That holds on every address. The `workers.dev` and preview addresses are switched off, and would refuse too.
- Flame graphs are web pages that a run produced. They open in a sandbox and cannot read the rest of the site.
- When the login is missing or set up wrongly, the site refuses everybody. A missing setting stops the deploy.
- After each deploy the workflow asks for the site's data without a login and fails if it gets any.
- The workflows stop when the repository is public. Its results would be public with it.
- The job that measures gets neither the token that writes to the repository nor the Cloudflare token.

The name of the site is not secret: like that of every HTTPS site, it appears in public certificate logs.

Everyone who can read the repository can read the results. The Access policy decides who can read the site, so let it name
the same people. With [GitHub as the login method](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/github/)
it can name the GitHub team that has access to the repository. Neither the site nor its MCP server asks GitHub again:
someone you remove keeps access until their session ends, or until you revoke it in Zero Trust.

### Not there yet

- **AI agents that start runs**: they only read.
- **Approvals**: there is no label with which a writer starts the request of somebody else. They open it themselves.
- **Machines in the cloud** other than the untested template for AWS above.
- **Files over 25 MiB**: Cloudflare takes no larger file. The site workflow then stops and names the file. The
  site stays as it was, and the results are safe on the `results` branch.
- **More files than your Workers plan takes**: 20,000 per site on the free plan. A run adds about 33 files today, so
  that is roughly 600 runs. To see it coming, open the last run of the **site** workflow: the step *Build the site*
  ends with `N files ready`, and warns when there are more than 20,000. Remove old runs from the `results` branch, or
  use a paid plan, before that.

## Without GitHub Actions

One command on your computer publishes finished runs as the same site as [GitHub and Cloudflare](#github-and-cloudflare):
a Cloudflare Worker behind your own login, with the same read-only MCP server. The results are kept in a private
repository or in a folder. No workflow, runner or image is involved.

**A deploy to a real Cloudflare account has not been tested yet.** The tests use stand-ins for Cloudflare, GitHub and
GitLab. Read the first run's output to the end.

**1. What the computer needs:**

- Linux or macOS. On Windows use WSL, which is not tested
- git, Python 3.11 or newer with [uv](https://docs.astral.sh/uv/), and Node.js 22.19 or newer with npm
- a checkout of this repository. The site is built from it. The image cannot do this, because it has no npm:

  ```bash
  git clone https://github.com/LakeDive/bench.git && cd bench && uv sync
  ```

- access to Cloudflare, the npm registry and, for a repository, its host
- a domain in your Cloudflare account

**2. Set up the login first**, in the Cloudflare dashboard: Zero Trust → Access controls → Applications, a new
self-hosted application. Its public hostname is the address of the site, for example `bench.example.com`, with no path. Its
policy says who may sign in. Do this before the first deploy.

**3. Set the settings.** Put them in a file outside the checkout, for example `~/bench-site.env`:

```bash
export CLOUDFLARE_ACCOUNT_ID=0123456789abcdef0123456789abcdef
export LAKEDIVE_SITE_NAME=bench-private
export LAKEDIVE_SITE_DOMAIN=bench.example.com
export LAKEDIVE_ACCESS_TEAM=example.cloudflareaccess.com
export LAKEDIVE_ACCESS_AUD=<the 64 characters of the AUD tag>
```

Then `source ~/bench-site.env`. A new shell knows none of them: do it again there, also before `--check-only`.

| variable | where it comes from |
|---|---|
| `CLOUDFLARE_ACCOUNT_ID` | dashboard → Workers & Pages → Account details |
| `LAKEDIVE_SITE_NAME` | you pick it: the name of the Worker, for example `bench-private` |
| `LAKEDIVE_SITE_DOMAIN` | the hostname of step 2: a name in a domain of that account which nothing uses yet |
| `LAKEDIVE_ACCESS_TEAM` | your team domain, for example `example.cloudflareaccess.com` (Zero Trust → Settings) |
| `LAKEDIVE_ACCESS_AUD` | the **Application Audience (AUD) tag** of the application of step 2 |

Two logins are needed. Do not write tokens into that file. Type each one in the shell where you publish, so that it is
in no file and not in the shell's history: `read -rs CLOUDFLARE_API_TOKEN && export CLOUDFLARE_API_TOKEN`.

- **Cloudflare**: `CLOUDFLARE_API_TOKEN` with *Account → Workers Scripts → Edit*, *Account → Access: Apps and Policies →
  Read* (to verify the Access login rule before deploying), and *Zone → Workers Routes → Edit* on the site's domain only.
  (You can still sign wrangler in with `npx wrangler@4.177.0 login`, but `CLOUDFLARE_API_TOKEN` is required for the
  pre-deploy Access rule check.)
- **The results repository**, if you use one: `GITHUB_TOKEN` or `GITLAB_TOKEN`, which may read and write that repository
  only. Or leave it out: git then uses its own login, and `gh` or `glab` must be installed and signed in, because the
  command asks whether the repository is private.

**4. Choose where the results are kept**, and always name the same place in `--results-repo`:

- **A private repository** on github.com or gitlab.com, for example `https://github.com/acme/bench-results`. It can be
  empty; the runs go to its `results` branch. The command asks the service first. A public or internal repository, or no
  clear answer, stops it. For another host it cannot ask: add `--results-repo-is-private` if only people who may see the
  results can read the repository. When git's own settings (`insteadOf`, `pushurl`) lead to another repository than the
  one you name, the command stops too.
- **A folder**, for example `~/bench-results`. Create it first and keep a backup: it is the only copy. Keep it outside
  any git checkout: a commit there could publish the results, so the command stops when git does not ignore it. The file
  `.lakedive-results-id` in it tells the site which results it shows, so it moves with the folder.

**5. Try it, then publish.** Runs are the folders `results/<run_id>` that `ldbench run` wrote:

```bash
uv run ldbench publish-private-site results/<run_id> --results-repo https://github.com/acme/bench-results --dry-run
uv run ldbench publish-private-site results/<run_id> --results-repo https://github.com/acme/bench-results
```

`--dry-run` builds and scans everything (every file to deploy, including compressed files, for keys, tokens, passwords,
AWS account IDs, private addresses, e-mail addresses, home folders and optional `--forbid-words FILE`), but pushes,
deploys and checks nothing. To run `--dry-run` without a network, prepare `node_modules` once with
`npm ci --prefix web/bench --ignore-scripts --no-audit --no-fund` and
`npm ci --prefix src/ldbench/templates/private-site/wrangler --ignore-scripts --no-audit --no-fund`, then pass
`--dry-run --offline` with a local results folder.
The real command first checks the Cloudflare Access application and policies (refusing a missing rule, a `bypass` rule,
or an open `everyone` rule), compares with the site that is there, adds the run, builds and scans the site, deploys it,
and probes every kind of path without a login (`/`, `/index.html`, `/data/*`, `/assets/*`, `/runs/<id>/result.json`,
`/mcp`). If any path answers without a login, it replaces the Worker with one that refuses everything.
Then open the address: Cloudflare asks for the login. [Connect AI agents](#connect-ai-agents) works the same.

If something else uses the address already, wrangler asks before it takes it. In a script or a pipe there is no terminal
to ask in, and wrangler would just take it. So the command first asks Cloudflare who has the address. It goes on only when
that is the Worker of this site already, and stops when it is not, or when it cannot tell. It can ask only with
`CLOUDFLARE_API_TOKEN`, not with the login of `wrangler login`. Make the first deploy in a terminal. Or look in the
dashboard that nothing else uses the address, and add `--replace-site` this one time. The same holds after a deploy where
you answered "no": the Worker is there then, but without the address.

### Later

- **Add runs**: the same command with the new run folders. A run that is there already is never replaced.
- **Remove a run**: delete `runs/<run_id>` from the folder, or from the `results` branch with a commit. Then run the command
  without a run folder and with `--dry-run`: it says how many runs the site will have. Look at `--results-repo` once more,
  because the next step compares nothing. Then run it with `--replace-site` instead of `--dry-run`. Without that it stops,
  because the site would lose a run. Git keeps the run in the history of the branch.
- **Check again**: `uv run ldbench publish-private-site --check-only`, with the settings of step 3. It changes nothing.
- **Update LakeDive**: `git pull && uv sync` in the checkout, then the command without a run folder.
- **Take the site down**: Workers & Pages → the Worker → Settings → Delete. Delete the Access application after that, not
  before. The results stay where they are.

### What the exit code means

| code | meaning |
|---|---|
| 0 | published, and nobody gets in without a login. With a warning: the site refuses everybody, also with a login, and the text says what to look at |
| 1 | stopped, and the message says why. Before the deploy the site stays as it was; the run can be in the results already. **OPEN** in the message: the site answered without a login. The command then puts a Worker in its place that refuses everything, and says if that did not help |
| 2 | wrong command line |
| 3 | deployed, but **not verified**: no clear answer within 5 minutes. A new domain can need longer. Run `--check-only` until it ends with 0 |

### What it does not do

- **It replaces a site only with the same results.** It stops when the deployed site shows the results of another
  repository or folder, or a run that the results do not have, or when it cannot tell. The results then stay as they were
  too. `--replace-site` deploys anyway.
- **More than 30,000 runs**: the Worker keeps a short hash of each run in its variables, and Cloudflare limits those. The
  command then stops. The limit on the number of files comes much earlier.
- **Use one results source per site.** The site workflow of the GitHub install deploys without this comparison, so let
  it and this command use the same repository, or different sites.
- **Two people who publish at the same moment**: the later deploy wins. Both sites contain everything that was in the
  results repository when they were built, so publish again if a run is missing.
- **Tokens** go only where they are needed: the repository's to its service and to git, Cloudflare's to wrangler and to the
  question who has the address. Never to npm, the build, a command line, a message or a file. But npm and the
  packages run as your user, like any program you start. Their versions are locked and their install scripts are off.
- **Links**: the site links to no repository, workflow or request form. If the results are in a private repository on
  github.com that also has the workflows of the GitHub install, set `GITHUB_REPOSITORY=owner/name` to that repository.
  The site then links to it and to its **benchmark** workflow, not to the issue form.

The limits of [the GitHub install](#not-there-yet) on file size and number of files hold here too.

## Trino in a Kubernetes namespace

The ways above measure a Trino you already run. ldbench can also deploy one itself, a fresh Trino for every
configuration, into one namespace of a Kubernetes or OpenShift cluster. That compares builds (a release against your
patched image), settings, access control and load, like the hosted profiles. What a run does is in
[how-to: Running on Kubernetes](how-to.md#running-on-kubernetes).

**Use a release newer than v0.3.0 in the commands below.** v0.3.0 does not have them yet.

**1. Mirror the images** (air-gapped only), on a machine with Docker that reaches both the internet and your registry,
after `docker login registry.internal`. This prints the `docker` commands for the storage, the catalog, OPA,
the storage proxy and the Trino releases you name (the release that loads the data is always included); check them, then
pipe them to `sh`:

```bash
docker run --rm ghcr.io/lakedive/bench:v0.3.0 \
  images mirror --to registry.internal/mirror --trino 483,484 --dry-run
```

`LDBENCH_IMAGE_REGISTRY=registry.internal/mirror` then makes every default image come from there, for example
`registry.internal/mirror/trinodb/trino:484`; `ldbench images list` shows them. `latest` and release numbers are
looked up in your mirror's tags, not on Docker Hub. Your own builds need no mirroring: a request names them, for
example `image:registry.internal/acme/trino:484-acme1`.

**2. Grant a namespace.** A cluster admin runs this once, from a checkout of
[`deploy/kubernetes/access`](../deploy/kubernetes/access/):

```bash
deploy/kubernetes/access/grant.sh -n ldbench -d 720h --cpu 80 --memory 320Gi \
  --registry-auth registry-login.json -o ldbench.kubeconfig
```

`registry-login.json` is a docker `config.json` with the login of that one registry, not your own
`~/.docker/config.json` ([how to make one](how-to.md#granting-access-cluster-admin-once)); it becomes the namespace's pull secret
`regcred`. The kubeconfig holds only a token of the namespace's service account. What the script locks down and how to
revoke the access: [how-to: Granting access](how-to.md#granting-access-cluster-admin-once). With a CI runner inside the
cluster, add `--allow-from-namespace <runner namespace>` and set `access: service` in the profile. On OpenShift, set
`pod_security_context: none` in the profile.

**3. Write the files** into a clone of your GitLab or GitHub project, and commit them:

```bash
docker run --rm -v "$PWD:/repo" ghcr.io/lakedive/bench:v0.3.0 \
  init-onprem --provider gitlab --profile onprem-k8s --kubernetes-namespace ldbench \
  --image-registry registry.internal/mirror --image registry.internal/lakedive/bench:v0.3.0 --out /repo
```

Leave out `--image-registry` and `--image` with internet access. Adjust the workers, the resources per pod, the scale
factors and the load limits in `profiles/clusters/onprem-k8s.yaml`. On GitLab, then install as above without the Trino
address: the install keeps your files and adds the labels, variables and schedule. On GitHub (`--provider github`),
follow [GitHub and Cloudflare](#github-and-cloudflare) from step 2.

**4. Add the secrets**, as CI/CD variables (GitLab) or repository secrets (GitHub). In GitLab, make both *Protected*, so
only jobs of protected branches get them (the bot's schedule runs on `main`). GitLab cannot mask a kubeconfig, because it
has several lines; as a variable of type *File*, jobs see its path instead of its text:

| name | value |
|---|---|
| `LDBENCH_KUBECONFIG` | the file of step 2 (GitLab: type *File*, protected) |
| `DOCKER_AUTH_CONFIG` | the private registry's login, the text of `registry-login.json` (GitLab: protected, and masked if GitLab accepts it) |

These profiles need no `TRINO_PASSWORD`. The jobs need no Docker: ldbench reads images from the registry itself, with
that login and the CA in `LDBENCH_CA_BUNDLE`. `LDBENCH_INSECURE_REGISTRIES=host:port` allows a registry without TLS.

Not possible without internet: pull-request and branch targets (they are cloned from GitHub and built with Maven; use
`image:` targets), and the list of commits between two targets, which a request runs without. Profile mode does not work
on Kubernetes.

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
- **No internet.** Use TPC-H, TPC-DS, SSB, hierarchy or logistics. ClickBench downloads its data from the internet.
- **Profiles that start their own Trino** (`cluster.type: docker`) also need these images in your registry, named
  in CI/CD variables: `LDBENCH_TRINO_IMAGE_REPO` (for example `registry.internal/trinodb/trino`; name releases by
  number, such as `484`), `LDBENCH_SEAWEEDFS_IMAGE`, `LDBENCH_REST_CATALOG_IMAGE` and, for access control,
  `LDBENCH_OPA_IMAGE`. Or copy them all with `ldbench images mirror` and set only `LDBENCH_IMAGE_REGISTRY`
  ([how](#trino-in-a-kubernetes-namespace)). Profiles of an existing cluster, which the install writes, need only this
  image.
- **Upgrading**: [upgrade.md](upgrade.md). It is the same few commands with the new version.
