# Adding a profile

A benchmark request can only pick names that someone reviewed. Those names are **profiles**: small YAML files.
Nobody types Trino properties, worker counts or memory into a request.

| kind | file | what it sets |
|---|---|---|
| **cluster profile** | `clusters/<name>.yaml` | where Trino runs (a cluster ldbench starts, or your existing cluster), its memory, scale factors, how many targets |
| **preset** | `presets.yaml` | warmups, measured runs and rounds per query (`quick`, `standard`, `thorough`) |
| **settings variant** | `variants/<name>.yaml` | sets of Trino settings that every target runs with, compared side by side |
| **access control** | `access/<name>.yaml` | how Trino checks access (`opa`, `opa-batched`) |
| **load test** | `load/<name>.yaml` | concurrent users, duration per level |
| **storage delay** | `storage/<name>.yaml` | latency and bandwidth of a [simulated object store](how-to.md#simulate-a-slower-object-store), with the source of the numbers; for run configs and `--storage-delay`, not for requests |

Where the files live:

- **Hosted service** (bench.lakedive.org): `src/ldbench/profiles/` in this repository. New ones come by pull request.
- **On-prem**: `profiles/` in your own GitLab project ([install](install.md) adds the first one). ldbench adds your
  files to the built-in ones, so upgrades never conflict with them.

`ldbench profiles list` shows every profile that is loaded, built-in and yours.

---

## Add a cluster profile on-prem (your existing Trino cluster)

This is the common case: one profile per Trino cluster you want to benchmark.

1. Create `profiles/clusters/<name>.yaml` in your GitLab project. The file name and `name:` must match.

   ```yaml
   name: prod-staging
   title: Staging Trino cluster
   status: available                  # requests can use it (planned = listed, not usable yet)
   runner: onprem-runner              # GitHub runner label; GitLab ignores it
   cluster:
     type: external                   # an existing cluster: ldbench measures the version it runs
     url: https://trino-staging.internal:8443
     catalog: iceberg                 # a writable catalog for the benchmark tables
     user: ldbench
     password_env: TRINO_PASSWORD     # name of the CI variable with the password, never the password itself
                                      # (or a token: see "Token login" below)
     insecure: false                  # true only for self-signed TLS (better: set LDBENCH_CA_BUNDLE)
   resources: {}
   scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100]}
   max_targets: 1                     # an existing cluster is one target: `external`
   load: {max_users: 32}              # optional: allow load tests up to 32 users
   ```

2. If this profile's user has its own password, add one more masked CI variable (for example
   `TRINO_STAGING_PASSWORD`) and put its name in `password_env`. See [several Trino users](#several-trino-users).
3. Add the profile name to your issue template (`.gitlab/issue_templates/benchmark.md`, under *Cluster profile*),
   so people can pick it.
4. Check it, commit and push:

   ```bash
   docker run --rm -v "$PWD":/work -w /work -e LDBENCH_PROFILES_DIR=/work/profiles \
     ghcr.io/lakedive/bench:v0.3.0 profiles list
   git add profiles && git commit -m "Add prod-staging profile" && git push
   ```

The next issue that names `prod-staging` runs on it. You can also add the file in GitLab's web editor; the check
is optional.

All fields of an existing-cluster profile, with replay of the cluster's own audit table:
[`external-example.yaml`](../src/ldbench/profiles/clusters/external-example.yaml).

A profile that deploys Trino into a Kubernetes namespace instead (`cluster.type: kubernetes`):
[install](install.md#trino-in-a-kubernetes-namespace) and [its fields](how-to.md#the-cluster-profile).

## Several Trino users

A profile runs as one Trino user: `user` and `password_env` (the name of the CI variable that holds the password).
For several users, add one profile per user, on the same cluster or on different ones, each with its own variable:

`profiles/clusters/staging-etl.yaml`:

```yaml
name: staging-etl
title: Staging, ETL user
status: available
runner: onprem-runner
cluster:
  type: external
  url: https://trino-staging.internal:8443
  catalog: iceberg
  user: etl_bench
  password_env: TRINO_ETL_PASSWORD
resources: {}
scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100]}
max_targets: 1
```

`profiles/clusters/staging-bi.yaml` is the same file with `name: staging-bi`, `user: bi_bench` and
`password_env: TRINO_BI_PASSWORD`. Then add `TRINO_ETL_PASSWORD` and `TRINO_BI_PASSWORD` as masked CI/CD variables.
A request picks the user by picking the profile.

To replay the cluster's own traffic as many users, you need no password per user: one service user that Trino
allows to impersonate others (`replay.identity: [impersonate]`, see
[`external-example.yaml`](../src/ldbench/profiles/clusters/external-example.yaml)).

**Passwords from Vault or another secret store.** The passwords are read by the CI job, not by Kubernetes, so the
External Secrets Operator does not reach them. Use GitLab's own `secrets:` keyword (GitLab Premium) in your
`.gitlab-ci.yml`, with `file: false` so the variable holds the password itself:

```yaml
issue-bot:
  id_tokens:
    LDBENCH_ID_TOKEN: {aud: lakedive-bench-progress}
    VAULT_ID_TOKEN: {aud: https://vault.internal}
  secrets:
    TRINO_ETL_PASSWORD:
      vault: trino/etl/password@kv     # path trino/etl, field password, engine mount kv
      file: false
    TRINO_BI_PASSWORD:
      vault: trino/bi/password@kv
      file: false
```

Set `VAULT_SERVER_URL` (and `VAULT_AUTH_ROLE` if needed) as CI variables; see GitLab's
[Vault secrets guide](https://docs.gitlab.com/ci/secrets/hashicorp_vault/). Upgrades never change that file,
so these lines stay.

## Token login

A cluster that accepts bearer tokens ([JWT authentication](https://trino.io/docs/current/security/jwt.html) in
Trino) takes one of these instead of `password_env`:

| key | what it names |
|---|---|
| `token_env` | the environment variable (CI variable) with the token |
| `token_file` | the absolute path of a file with the token. It is read again for every request, so a token that something else renews, such as a Kubernetes service account token or a Vault agent, works in runs that are longer than the token's lifetime. Whatever renews it must replace the file in one step (write a new file, then rename it): a half-written token is not noticed |

```yaml
cluster:
  type: external
  url: https://trino-staging.internal:8443
  catalog: iceberg
  user: ldbench                      # the user of the token, or one it may impersonate
  token_env: TRINO_TOKEN
```

- A cluster has exactly one login method. The same keys work in `replay.cluster`, in a run config's `cluster`
  sections and as `--token-env` / `--token-file` of `ldbench discover` and `ldbench external`.
- A `token:` or `password:` with the secret itself is rejected: run configs are copied into the results.
- The token goes only to the address in `url`, only over https (plain http only to localhost), and not to another
  address the cluster redirects or links to. If Trino is behind a proxy and its links point elsewhere, fix that
  first (`http-server.process-forwarded` in Trino).
- With an `http://localhost` address and `HTTP_PROXY` or `ALL_PROXY` set, add the host to `NO_PROXY`. Otherwise the
  token would go to the proxy in clear text, so `ldbench` refuses to start.
- A token has at least 16 characters.
- `ldbench` does not renew a token itself. A token in `token_env` must outlive the run.

On GitLab the job can sign in with its own ID token, so there is no secret to store. In `.gitlab-ci.yml`:

```yaml
issue-bot:
  timeout: 2h                        # GitLab's ID tokens expire with the job's timeout, or after 5 minutes without one
  id_tokens:
    LDBENCH_ID_TOKEN: {aud: lakedive-bench-progress}
    TRINO_TOKEN: {aud: trino}
```

Trino must trust GitLab's signing keys and map the token's `sub` claim to a user. The GitHub workflows pass the
repository secrets `TRINO_PASSWORD` and `TRINO_TOKEN`; for another name, add it to the *Run* step of your
`benchmark.yml`.

## Add a settings variant (hosted or on-prem)

`variants/<name>.yaml` lists the configurations to compare. The first is usually the defaults:

```yaml
title: Dynamic filtering on and off
description: Runs every target with its default settings and with dynamic filtering disabled.
variants:
  - name: default
  - name: no-dynamic-filtering
    description: dynamic filtering disabled
    session: {enable_dynamic_filtering: false}   # session properties
    # config: {...}     config.properties (only on clusters ldbench starts)
    # catalog: {...}    catalog properties (only on clusters ldbench starts)
```

On an existing cluster (`type: external`) only `session:` applies, because ldbench does not restart that cluster.
Presets, access control and load tests work the same way: copy a built-in file from
[`src/ldbench/profiles/`](../src/ldbench/profiles/) into the matching folder and change it.

## Add a profile to the hosted service (pull request)

1. Add the file under `src/ldbench/profiles/` (for example `clusters/large-vm.yaml`).
2. Add the new name to the three places that list the choices:
   - `.github/workflows/benchmark.yml` (the `workflow_dispatch` input options)
   - `.github/ISSUE_TEMPLATE/benchmark.yml` (the dropdown)
   - `mcp/src/index.ts` (only for presets, variants, access control and load tests)
3. Run the check; it fails until all three match the files:

   ```bash
   uv run ldbench profiles check
   ```

4. Open a pull request. Say who provides the hardware for a new cluster profile ([funding.md](funding.md)).
   Not ready to write the file? Open a [profile proposal](https://github.com/LakeDive/bench/issues/new?template=profile.yml).

Results from different cluster profiles are never compared or charted together: the machine class in every
report includes the profile.
