# LakeDive Bench (`lakedive-bench` / `ldbench`)

[![ci](https://github.com/LakeDive/bench/actions/workflows/ci.yml/badge.svg)](https://github.com/LakeDive/bench/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

Open-source benchmarks for analytical query engines on **Apache Iceberg** and lakehouse tables: standard TPC-H, TPC-DS and
ClickBench workloads plus LakeDive's own recursive-query and access-control benchmarks, run against
any Trino build (releases, custom registry images, forks, branches, pull requests, or existing on-prem clusters),
with results checked against official answers where they exist (TPC-H and TPC-DS) and otherwise between the builds, full resource telemetry, and an interactive React dashboard.
JMH micro-benchmarks from Trino's test sources can be compared between two builds the same way.

One of LakeDive's main goals is to make it easy for **AI coding agents to improve query engines**: an agent can
request a benchmark of its change, read the verified results and plan diffs, and iterate, all through the
[LakeDive MCP server](#built-for-ai-coding-agents).

**Organization:** https://lakedive.org ·
**Results site:** https://bench.lakedive.org ·
**Benchmark your change:** [request a benchmark](https://bench.lakedive.org/request)

## Documentation

| I want to | guide |
|---|---|
| benchmark a Trino change on bench.lakedive.org | [request a benchmark](docs/getting-started.md), then [every option](docs/how-to.md) |
| connect an AI agent | [AI agents](docs/ai-agents.md), all tools in [mcp/README.md](mcp/README.md) |
| run LakeDive next to my own Trino, also without internet | [install](docs/install.md): Helm, Docker Compose, GitLab only, a private GitHub repository with the site behind your Cloudflare login, or that site published from your computer |
| upgrade my install | [upgrading](docs/upgrade.md) |
| add a cluster, Trino user, variant or preset | [adding a profile](docs/profiles.md) |
| know what the benchmarks, data and queries are | [benchmarks](docs/benchmarks.md) |
| change this repository | [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md) |

The same pages, easier to read: [bench.lakedive.org/docs](https://bench.lakedive.org/docs).
Also: [hardware and funding](docs/funding.md) · [governance](GOVERNANCE.md)

> Results derived from TPC-H / TPC-DS / ClickBench / SSB are not comparable to published results.

## Built for AI coding agents

Improving a query engine safely needs a tight loop: change the code, measure it on real workloads, see exactly
which queries and plans moved, and try again. LakeDive Bench gives an AI coding agent that whole loop through the
**LakeDive MCP server** at `https://bench.lakedive.org/mcp` (Claude, Codex, Cursor and other MCP clients;
GitHub or GitLab sign-in, so requests are opened under the developer's own account):

1. **Request a benchmark** of any Trino branch, fork or pull request against its base (`open_benchmark_issue`,
   `open_jmh_issue`). Requests on the shared runners start automatically.
2. **Read verified results**: per-query wall time, engine-reported CPU (`total_cpu_ms`), external cgroup v2 CPU
   (`engine_cpu_ms`), memory and input bytes with confidence intervals, checked
   against official answers for TPC-H and TPC-DS, otherwise between the builds (`get_run_summary`, `compare_configs`).
3. **Find the cause**: query plan diffs, flame graphs and the largest regressions across all published runs
   (`get_query_plan_diff`, `get_run_profiling`, `get_query_profile`, `explore_query_changes`).
4. **Learn the workloads**: every benchmark and its queries, with plain-English descriptions and tags
   (`list_benchmarks`, `search_queries_catalog`).

The same reviewed profiles and fair-measurement rules apply to agents and people, so an agent cannot tune the
benchmark to flatter its change. Branch and pull request runs are listed on the
[community page](https://bench.lakedive.org/community). Setup and the full tool list: [mcp/README.md](mcp/README.md).
[AGENTS.md](AGENTS.md) is the guide for agents that change this repository.

## Scope today

- **Table format: Iceberg only.** Every benchmark reads Iceberg tables (Parquet, format v2)
  through an Iceberg REST catalog on S3-compatible storage. Hive, Delta Lake or other
  connectors are not implemented yet.
- **Engines: Trino, DuckDB and DataFusion.** The last two run next to ldbench or
  [on a server of their own](docs/how-to.md#duckdb-and-datafusion-on-a-server-of-their-own)
  (how they compare: [DuckDB](docs/how-to.md#trino-and-duckdb-in-one-run), [DataFusion](docs/how-to.md#datafusion)).
  The rest (data, queries, validation, reports) is shared. Other engines can be installed next to ldbench as
  [plugins](#adding-an-engine-or-connector) for local runs; requests on bench.lakedive.org run Trino only, and so do
  replays and JMH. Load tests run Trino, DuckDB, DataFusion and plugins with the capability `concurrent_sessions`,
  `check-sql` those with `explain`.
- **Benchmarks:** TPC-H (22 queries), TPC-DS (99), ClickBench (43) and the Star Schema Benchmark
  (SSB, 13, on data derived from TPC-H), and two ldbench benchmarks:
  **hierarchy** (20 queries: `WITH RECURSIVE` over 30-level trees, 15 to 22 joins of every kind, CTEs
  read several times, windows, ROLLUP / CUBE; on TPC-DS tables) and **logistics** (42 queries: Trino
  with Open Policy Agent row filters, column masks and metadata access checks, a 1,000-column table
  and 1,000 empty tables). What the data is, how it is loaded and what each query does:
  [docs/benchmarks.md](docs/benchmarks.md).
- **Query tags** say what kind of work each query does (`aggregation`, `window`, `point-lookup`,
  `many-joins`, `recursive`, `authorization`, `metadata`, ...), so the same kind of query can be
  selected from every benchmark: `queries: tag:window`, `ldbench queries -b all -t point-lookup`,
  the `by-tag` workflow. `ldbench tags` lists them with their counts.

## How to run a benchmark

### 1. From the request page (recommended, no setup)

1. Fill in the [request page](https://bench.lakedive.org/request): pick what your change is (a Trino pull request,
   a branch or commit, a Docker image or two releases) and the page writes the targets and opens a prefilled issue.
   Or open [the issue form](https://github.com/LakeDive/bench/issues/new?template=benchmark.yml) directly:
   description, baseline and change (release, image, fork branch or pull request), benchmark, scale factor,
   table layouts, cluster profile, repetitions, queries (`all`, `quick`, tags like `tag:window` or a
   list), an optional query filter (regular expression, e.g. `avg\s*\(`), settings variants and
   access control (`opa`, `opa-batched`).
2. A bot checks the request and comments what will run.
3. On the free GitHub runner profiles (`gh-standard`, `gh-distributed`) it **starts automatically, no approval
   needed**, a few requests per person at a time. These runs are treated as untrusted code (read-only token, no
   secrets, nothing saved to shared caches). Only `colab-highmem` waits until a maintainer adds `benchmark: approved`.
4. The bot posts the summary and a link to the report, and closes the issue. The report is an unlisted run with a
   share link; only a maintainer's `benchmark: publish` puts a run on `bench.lakedive.org`.

### 2. From the Actions tab (maintainers)

Actions → **benchmark** → Run workflow, with the same fields. Other workflows: **sweep** (every Nth
release in one job), **by-tag** (the queries with given tags from every benchmark), **jmh** (a JMH
benchmark of two builds), **release-watch** (daily, new release vs previous), see [Automation](#automation).

### 3. Locally (development)

Requirements: Docker and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run ldbench stack up                                   # SeaweedFS (S3) + Iceberg REST catalog
uv run ldbench dataset build -b tpch --sf 1               # generate + load once (~2 min)
uv run ldbench compare 483 484 -q quick -n 3              # Trino release 483 (baseline) vs 484, quick subset
uv run ldbench compare 483 484 -b tpcds --rounds 2        # same two Trino releases, full TPC-DS
uv run ldbench compare 484 github:me/trino@my-branch -m 'avg\s*\('   # Trino 484 vs your branch, queries using avg()
uv run ldbench compare 484 pr:12345 -b tpcds -q tag:window             # Trino 484 vs trinodb/trino PR 12345, window queries
uv run ldbench gate results/<run_id> --confirm                        # exit code: 0 pass, 1 regression, 2 can't tell
uv run ldbench dataset build -b logistics --sf 1                      # access control benchmark
uv run ldbench compare 484 -b logistics \
    --variants src/ldbench/profiles/variants/access-control.yaml      # no access control vs OPA vs batched OPA
uv run ldbench jmh pr-base:31502 pr:31502 -m trino-spi -b BenchmarkFloatingPointToDecimal
```

Results go to `results/<run_id>/{result.json,report.html,summary.md}`; open `report.html`.

## Architecture and flow

LakeDive Bench is one codebase that runs in two places: the **hosted service** (this repository, GitHub Actions,
bench.lakedive.org) and **on-prem installs** next to a company's own Trino clusters. Both have the same four parts:

| part | what it does | hosted | on-prem |
|---|---|---|---|
| **Requests** | an issue form the bot reads (`request.py` validates every field) | issues on [LakeDive/bench](https://github.com/LakeDive/bench/issues) | issues in your own GitLab project, which the install creates and prepares (no fork of this repository); with GitHub, issues in your private repository, from people with write access |
| **Runner** | `ldbench` (on-prem: in the `ghcr.io/lakedive/bench` image): gets the targets, the data and a Trino cluster, measures, reports | GitHub Actions on free runners (`gh-standard`, `gh-distributed`) or a Google Colab runtime (`colab-highmem`) | your CI runner, against your existing cluster (target `external`) or clusters it starts |
| **Results** | one folder per run (`result.json.gz`, `summary.md`, load and profile files) on a `results` branch | `results` branch of this repository | `results` branch of your project |
| **Site + MCP** | the React site (`web/bench`) built from the results branch, and the MCP server (`mcp/`) that lets agents open requests and read every run | bench.lakedive.org on Cloudflare Pages, MCP at `https://bench.lakedive.org/mcp` | the same image, with Helm (`deploy/helm/lakedive-bench`) or Docker Compose on your own domain, or the site alone on GitLab Pages or, behind a login, on your own Cloudflare account |

### From request to results

```
 1. request    the site's request page, the issue form, an agent (MCP open_benchmark_issue) or the CLI
                 └─ opens an issue in the deployment's repository
 2. check      the bot validates the issue and comments exactly what will run (or what to fix)
 3. approve    hosted free runners start on their own (as untrusted code: read-only token, no secrets);
               Colab and on-prem profiles wait for a maintainer's `benchmark: approved` label
 4. run        prepare targets and datasets → one fresh cluster per configuration → measure
                 └─ live progress (percent, query, time left) to the site's server, shown by the MCP tools
 5. report     the bot posts the summary and a share link (an unlisted run) in the issue and closes it
 6. publish    a maintainer's `benchmark: publish` copies the run to `runs/<id>/` on the results branch
 7. read       the site rebuilds from the results branch; the MCP server reads the same files
```

### What differs on-prem

- **Your cluster, your traffic.** Profiles of an existing cluster (`cluster.type: external`) measure the Trino version
  the cluster runs and can **replay** a window of its audit table (the cluster's own queries
  at their original times and users). The hosted service has no cluster of yours, so replay exists only on-prem.
- **One image, a few commands.** `ghcr.io/lakedive/bench` holds the runner, the site, the MCP server, the Helm
  chart and a Compose file. Install is `helm install` (or `docker compose up`), which also creates and prepares the
  GitLab project. Air-gapped adds only `docker save`, `docker load` and `docker push`. Upgrading is the same
  commands with the new version.
- **Everything runs inside.** Requests, runs, results, the site and the MCP server (with GitLab or GitHub SSO) all
  run in your own project and network.
- **Or GitHub and Cloudflare.** `lakedive-bench init-onprem --provider github` writes the workflows for a private
  repository: they run what a person with write access requests on the site, push it to that repository's `results`
  branch and deploy the site to your own Cloudflare account, with a read-only MCP server. A Worker checks the Cloudflare Access login before every file and refuses everything when the
  login is not set up. Without GitHub Actions, `ldbench publish-private-site` publishes
  [the same site from your computer](docs/install.md#without-github-actions).

Setup: [install](docs/install.md) · [upgrading](docs/upgrade.md) · [adding a profile](docs/profiles.md).

## How it works

```
 request (issue / form / CLI)
   └─ validated: targets, benchmark, scale factor, layouts, profile, preset, queries
 prepare (in parallel, before any measurement)
   ├─ targets: pull the release image, or build the fork / PR once (mvnd) and cache it
   └─ datasets: generate or download raw Parquet → write Iceberg tables once per layout
      with a pinned Trino → ANALYZE only where the layout's source does it → manifest (cached)
 measure (one isolated Trino cluster per target × variant × layout, restarted every time)
   ├─ per query: warmup runs, measured runs, rounds alternate targets (A B A B)
   ├─ engine metrics from Trino's query info, the distributed plan, the result
   └─ results checked against the official answers (TPC-H, TPC-DS) or between configurations
 report: result.json + interactive HTML + Markdown summary → results branch → site
```

- **Canonical queries** are the official generator output (TPC-H `qgen -d`, TPC-DS kit templates
  with the specification's qualification parameters, ClickBench's own Trino queries). An engine
  that cannot run one uses an override file with a stated reason, shown in the report. Engines with another SQL
  dialect get the canonical query translated by SQLGlot, and results show the text each engine ran. A query that
  would mean something else there (integer division, a group in a regular expression) needs an override.
- **Engines must agree:** results of different engines are compared cell by cell: integers, text and dates exactly,
  other numbers with the tolerance of the answer check (0.01). The order of rows is not checked.
- **Write once, read by everyone:** all targets read the same Iceberg snapshot.
- **Version-aware configuration:** Trino renames catalog properties between releases; profiles in
  `src/ldbench/engines/trino/profiles.yaml` pick the right ones per version, and the report lists
  every effective setting that differs between configurations.

## Access control (OPA)

Trino can run with [Open Policy Agent access control](https://trino.io/docs/current/security/opa-access-control.html).
Access control is a reviewed profile in `src/ldbench/profiles/access/`, chosen per run (`access_control:` in a
request or run config, `--access-control` on the CLI) or per variant, and every cluster profile lists which ones
it allows:

| profile | what it is |
|---|---|
| `opa` | `access-control.name=opa`: one OPA request per check, row filters and per-column masks |
| `opa-batched` | the same with `opa.policy.batched-uri` and `opa.policy.batch-column-masking-uri` |
| `rules` | for comparing engines: Trino runs with `opa-batched`, every other engine enforces the same rules (`benchmarks/<name>/rules.yaml`) with its own access control. Not offered in request forms |

ldbench starts an OPA server (`openpolicyagent/opa`, pinned) next to the coordinator with the benchmark's
policy (`benchmarks/<name>/opa/*.rego`) or a permissive default that only allows; Trino only gets
`access-control.properties` when access control is on. On servers that your own scripts start, they
[start OPA too](docs/how-to.md#opa-on-your-own-servers). Queries can run as a policy **user**, which picks the row
filters and masks; queries that need access control (`requires: opa`) are skipped by configurations without it,
all other queries run in both modes. The `access-control` variants run the same targets without access control,
with `opa` and with `opa-batched` in one run, so the difference is the cost of the checks. The OPA container
publishes its `/metrics` on a free loopback port; the runner reads the count of policy queries (`v1/data`) before and
after each execution, so every query records `opa_requests` (a metric in the report, and a table in `summary.md`). Of the
built-in engines only Trino supports access control; a plugin does with the capability `access_control`.

## Table layouts

Each benchmark has published setups (unpartitioned, as in Trino's and ClickBench's own setups;
date-partitioned TPC-DS facts as in LST-Bench and spark-sql-perf) and clearly marked **ldbench
layouts** to see how a Trino version deals with organized data:

| kind | TPC-H | ClickBench | what it tests |
|---|---|---|---|
| sorted | `date-sorted` | `sorted` | min/max row-group pruning |
| partitioned | `date-partitioned` | `date-partitioned` | partition pruning during planning |
| bloom filters | `key-bloom-filters` | `bloom-filters` | Parquet bloom filters for equality lookups |
| control | | `small-row-groups` | same row-group size as sorted / bloom, nothing else |

One request can run several layouts; every target runs on each, and the report compares any two
configurations (versions, variants or layouts). `ldbench layouts` lists them with their sources.

Datasets are normally written by a pinned Trino release, so every target reads the same files.
To measure a change to the writer (for example Parquet page indexes or compression), a request can
set **loaders** (`default`, `baseline`, `change`, `target2`, ...): each named target also writes its
own copy of every layout (schema suffix `_w<commit>`), and every target reads every copy, e.g.
`loaders: baseline,change` compares files written by both builds. These copies are rebuilt in
every run and are not saved to the shared dataset cache.

## Feature manifest

Every run records what each target adds on top of the baseline. For targets in a GitHub
repository (`github:owner/repo@ref`, tree/commit URLs, `pr:N`, release numbers) the commits between
the baseline commit and the target commit are listed (GitHub compare API across forks, a treeless
fetch as fallback), with the branch name: the ref named in the target, or the optional **labels**
input (target names in order, comma separated, e.g. `labels: ,perf/my-branch` when the change is
given as a commit). The manifest appears in the request summary, `summary.md`, the HTML report
(section Features) and `result.json` (`manifest`). Commits of the baseline that a target lacks are
flagged. It never fails a run; problems are noted per target.

## What is measured

Per query and configuration, over the measured runs:

- wall time (with a 95% bootstrap interval per comparison), CPU, scheduled, planning and queued time
- physical input bytes and rows (also per table), processed rows, exchange data, peak memory, spill
- **Iceberg scan metrics** (recent Trino versions): data files and manifests scanned or skipped,
  bytes read from storage or from Trino's file cache, Parquet row-selection pushdowns, delete files,
  dynamic filters
- the distributed plan (captured **after** the last timed execution by default so `EXPLAIN` never warms metadata
  before the first run; configurable via `plans_timing`), whether it changed, its joins by kind and distribution
  (e.g. `SemiJoin PARTITIONED`), the result fingerprint, and validation status
- fairer comparisons: `--reverse-rounds` (`reverse_rounds: true`) reverses configuration order in every second round
  for both normal runs and load tests (with per-round results in the report), unequal CPU/memory/server/data/load
  limits trigger a warning above the table with each engine's real limits, and engine settings support optional
  `setting_sources` (link and date; settings without one are marked `source not given`)
- optional: **S3 requests** per query by operation and purpose, counted by a proxy in a separate untimed pass
  (`--storage-requests`, across Trino, DuckDB, and DataFusion, locally and on external S3 / `command` clusters), and
  runs with the simulated latency of a cloud object store (`--storage-delay`, local storage only); see
  [Storage requests and simulated latency](docs/how-to.md#storage-requests-and-simulated-latency)

The summary lists significant changes of wall time **and of CPU time** (what Trino's own release benchmarks flag
regressions on; less sensitive to noisy neighbours), the CPU geomean per configuration, and every query whose
bytes read from storage changed by 10% or more (pruning or pushdown changed; this does not depend on timing
noise).

## JMH micro-benchmarks

Most Trino performance pull requests are justified with a JMH benchmark from Trino's test sources
(`BenchmarkBlockSerDe`, `BenchmarkFloatingPointToDecimal`, ...) run by hand on master and on the branch.
`ldbench jmh BASELINE CHANGE -m <module> -b <regex> [-p name=values]` (and the `jmh` workflow) does it on one
machine: it builds the module with its test classes for both targets inside the JDK of the matching release
image, runs JMH for both builds alternately (one fork per run, `--rounds` times) and compares every benchmark and
parameter combination with a bootstrap 95% interval over all measurement iterations. By default both builds run
the change's benchmark classes (`--benchmark-source change`): pull requests often add or fix the benchmark itself,
and the same benchmark code then measures both builds' main code. Results:
`results/<run>/{summary.md,result.json,jmh.json}`. Anyone can request one with the
[JMH issue form](https://github.com/LakeDive/bench/issues/new?template=jmh.yml) or the MCP tool `open_jmh_issue`.

## Load tests, workload replay and telemetry

A normal run sends one query at a time, so it cannot show queuing, resource-group limits, memory contention,
GC pauses or spill under real traffic. Three additions cover that:

- **Telemetry** (`telemetry: true` in any run config, always on for load and replay): a background sampler that
  reads the `jmx` catalog and `system.runtime.queries` every 5 s (running, queued and blocked queries, drivers,
  cluster memory, per-node CPU, heap and GC, spill, running splits, running and queued queries per resource
  group, the harness's own CPU). It goes into `telemetry` of `result.json`. Every configuration also gets a
  **cluster profile**: version, nodes, JVM flags, memory pools, catalogs, every session property default, the
  resource group limits and the caches the cluster shows, plus what you provide (resource group file, catalog
  properties, caching, notes, labels).
- **Load** (`ldbench load`, or `load_preset` in requests): N concurrent users run benchmark queries, one level of
  users after the other (`--users 1,4,16`), on a fresh cluster per target x variant. Each user has its own seeded
  query order, optionally weighted (`--mix 'tag:point-lookup=80,tag:aggregation=20'`), so every configuration and
  every run gets the same work. Per level: queries per second, p50/p90/p95/p99 with intervals, queued time,
  failures, harness lag and cluster peaks. Hosted requests pick a reviewed preset (`profiles/load/`); cluster
  profiles limit the users. `variants/resource-groups.yaml` compares no resource groups with a limit of 2. Other
  engines can take part when they run several sessions at once
  ([how](docs/how-to.md#load-tests-of-other-engines)).
- **Replay** (the same request form, on a cluster profile whose `replay:` section lists its audit tables, e.g.
  on-prem; or `ldbench replay plan` / `replay run --profile ...`): a window of at most one hour from the cluster's
  audit table, each query started at its original time as its original user (impersonation, so OPA and resource
  groups see the same identity), with its source, client tags, catalog, schema and time zone. Only read queries
  are replayed, checked in three layers (source query, SQL check, read-only account recommended). Speed and
  multiplier levels (`--speed 1,1.5,2 --multiplier 1,2`) show the headroom. Filters: users, sources, query types,
  states, error types, catalogs, client tags, resource groups, `trinoname`, environments, minimum wall time.

**Resource groups** get their own view: per group and level the configured limits, peak and mean running and
queued queries, the share of time at the concurrency limit and with a queue, and the group's queries (count,
rejections, queued and wall percentiles, CPU), charted over time per run. Runs of the same work share a
`workload_id`; `ldbench report --workload <id>` (or `--same-as <run>`) puts them side by side with timelines, the
cost of each SQL group (literals removed) and the cluster profile fields that differ. `ldbench runs annotate <run>
--label x --notes ...` edits labels and notes afterwards. Every load and replay run also has `load.json` and
`events.csv` / `telemetry.csv` / `resource_groups.csv` / `sql_groups.csv` for your own analysis, published next to
`result.json`; the MCP tools `get_run_summary`, `compare_configs` and `list_published_runs` give agents the same data.
Load tests and replays are requested, run, published and shown like every other run: in the Runs list, on the run
page and in Compare, on the hosted site and on an on-prem deployment. Details:
[docs/how-to.md](docs/how-to.md#load-tests-and-workload-replay).

## Making runs faster without changing the results

- **`quick` query subsets** (7 TPC-H, 10 TPC-DS, 10 ClickBench queries, one per main execution
  pattern) and the **`quick` preset** (1 warmup + 3 runs) give fast feedback while developing a
  feature; a **query filter** (e.g. `avg\s*\(`) runs only the queries that use what you changed.
- **Datasets are cached** between runs and shared across layout combinations; only missing or
  changed layouts are rebuilt.
- **Preparation runs in parallel** (image pulls overlap with the dataset build) and always finishes
  before the first measurement, so it cannot disturb timings.
- **Source builds use mvnd** (the Maven daemon, parallel builds) and a cached Maven repository;
  published images (`image:...`) avoid building at all.
- **Every commit is built once**: GitHub runs push each source-built image to
  `ghcr.io/<owner>/ldbench-trino:git-<commit>` and later runs pull it instead of building
  (`LDBENCH_IMAGE_CACHE` locally; a failed pull just builds, a failed push never fails a run).
- **Little time without a query**: `time_use` in the results says where the time of a run went
  ([how-to](docs/how-to.md#where-the-time-of-a-run-goes)), servers that a script started are removed as soon
  as the next configuration does not use them, and `--no-plans` leaves query plans out of a run.
- **Profile mode** (optional): after the measurements, one profiled pass per configuration with
  operator summaries, GC / allocation / S3 counters and async-profiler CPU and allocation flame
  graphs, summarized in `profile.md` ([how-to](docs/how-to.md#profiling-a-change-profile-mode)), and a
  [query profile](docs/query-profile.md) of every query.
- Measurement itself stays isolated: one fresh cluster per configuration, the same warmup and
  repetitions for every target, and alternating rounds.

## Automation

| workflow | trigger | what |
|---|---|---|
| `issue-benchmark.yml` | issue opened / edited / labeled | parse and validate the form, comment, start free-runner requests at once (untrusted), others after approval |
| `issue-jmh.yml` | issue opened / edited / labeled | the same for [JMH requests](https://github.com/LakeDive/bench/issues/new?template=jmh.yml); they always start at once |
| `bench-job.yml` | called by `benchmark.yml` | the measurement job, once with trusted and once with read-only permissions |
| `benchmark.yml` | form (maintainers) / called | validate, prepare, run on the profile's runner (or a Google Colab runtime for `colab-highmem`), publish, report back |
| `release-watch.yml` | daily | new Trino release vs previous, TPC-H + TPC-DS |
| `sweep.yml` | form (maintainers) | releases every N versions in one job, so they are comparable |
| `by-tag.yml` | form (maintainers) | the queries with given tags from every benchmark that has them, one run each |
| `jmh.yml` | form (maintainers) / called by `issue-jmh.yml` | a JMH benchmark of Trino's test sources, two builds on one runner, read-only token |
| `site.yml` | after publishing / template changes | build the site from the `results` branch and deploy Pages |
| `ci.yml` | push / PR | lint, tests, profile choices, plan every query on the latest Trino, on DuckDB and on DataFusion, both also on TPC-H SF1 |

Requests only choose from reviewed options in `src/ldbench/profiles/`: **cluster profiles**
(where Trino runs, nodes, memory, allowed scale factors), **presets** (warmup / repetitions /
rounds), **variants** (sets of settings, including access control) and **access control** profiles. New ones
are added by pull request ([adding a profile](docs/profiles.md)). Results are
stored as `runs/<run_id>/result.json` on the `results` branch.

## Command reference

```
ldbench stack up|down|export FILE|import FILE
ldbench dataset build -b tpch|tpcds|clickbench|ssb|hierarchy|logistics --sf N [--layout NAME] [--loader 484]
ldbench dataset list
ldbench layouts [-b BENCHMARK]
ldbench queries -b tpcds|all [-q quick|tag:window] [-t TAG] [-m REGEX] [--show]   # selection and tags
ldbench tags                                      # query tags and their counts per benchmark
ldbench check-sql -b tpcds -t latest [--engine NAME] [--access-control opa]   # plan all queries on empty tables
ldbench targets resolve SPEC... | targets releases --every 10
ldbench prepare CONFIG.yaml [--list] [--from-dir DIR] [--no-tools] [--offline]   # prepare engines, images & tools
ldbench run CONFIG.yaml [-q all|quick|tag:X|q01,q06] [-m REGEX] [-n 5] [--rounds 2] [--offline]
ldbench compare BASE HEAD... [-b tpcds] [--sf 10] [--layout L] [-q quick] [-m REGEX]
                  [--variants FILE] [--access-control opa|opa-batched] [--workers N | --cluster FILE]
                  [--storage-requests] [--storage-delay s3-standard] [--engine NAME] [--no-plans] [--offline]
ldbench sweep --every 10 [--from 405] [--to latest]
ldbench jmh BASE HEAD -m MODULE -b REGEX [-p name=v1,v2] [--warmup 5] [-i 8] [--rounds 2]
ldbench load TARGET... [-b tpcds] [--users 1,4,16] [--duration 3m] [--mix 'tag:x=80,tag:y=20'] [--variants FILE]
                  [--distinct-users one|per-user|N] [--max-failure-share 0.05] [--stop-early] [--engine NAME] [--offline]
ldbench replay plan|run --profile P --table T --from F --to T [--filter 'users=x; !sources=y'] [--speed 1,2]
ldbench runs annotate RUN [--label L] [--notes TEXT] | runs export RUN... [--workload ID --out DIR]
ldbench report RESULT.json [OTHER.json ...] [--markdown summary.md] | report --workload ID [--label L]
ldbench gate RESULT.json [--baseline NAME] [--max-slowdown 20%] [--confirm] [--markdown FILE] [--json FILE]
ldbench request from-inputs|from-issue|from-json|sweep|by-tag|run    # used by the workflows
ldbench profiles list|check
ldbench publish RUN_DIR --results-repo PATH
ldbench init-onprem --provider github ... | private-request | publish-github | private-site   # private GitHub install
ldbench publish-private-site RUN_DIR... --results-repo URL|FOLDER [--forbid-words FILE] [--dry-run [--offline]]   # the same site, from your computer
ldbench site build --results PATH --out _site
```

Targets: `484` / `latest` (release image), `image:<ref>`, `tarball:<url-or-path>`,
`github:<owner>/<repo>@<ref>`, a GitHub tree/commit URL, `pr:<n>`, `pr-base:<n>` (merge base).
See `configs/example-compare.yaml` for a full run config.

## Repository layout

```
src/ldbench/
  benchmarks/<name>/      benchmark.yaml (tables, scale factors, layouts, subsets, overrides, user queries,
                          tags), queries/, answers/, overrides/<engine>/, descriptions.yaml, schema.yaml,
                          opa/ (access control policy)
  engines/                engine interface (base.py), plugin lookup, `ldbench engines check` (conformance.py)
  engines/trino/          target resolution and builds, version profiles, engine plugin, OPA default policy
  engines/_process.py     what engines that are a Python library share: packages, process, limits (and _worker.py)
  engines/duckdb/         DuckDB releases in a process of their own (worker.py)
  engines/datafusion/     DataFusion releases, on the Parquet files of the tables (worker.py)
  profiles/               cluster profiles, presets, variants, access control (reviewed choices for requests)
  prepare.py              prepare engines/images/tools ahead of time (--list, --from-dir) and offline pre-flight checks
  stack.py dataset.py     shared storage and catalog, dataset build
  storageproxy.py         optional S3 proxy: requests per query, simulated latency
  hiergen.py loggen.py    generated data of the hierarchy and logistics benchmarks (numpy, seeded)
  ssbgen.py               the star schema of SSB from TPC-H tables
  tags.py jmh.py          query tags (from the SQL), JMH comparisons
  runner.py validate.py   execution, metrics, plans, answer validation
  timeuse.py              where the time of a run went
  queryprofile.py         where the time of a query went, one format for every engine (docs/query-profile.md)
  request.py              request parsing and validation (issues, forms)
  stats.py report/ site.py  statistics, reports, results site
  gate.py                 pass or fail of a run for CI (`ldbench gate`)
scripts/                  query generation from the official tools, overrides, docs
deploy/kubernetes/        service account grant for a Kubernetes namespace (cluster type kubernetes)
deploy/aws-ec2-k3s/       example scripts for temporary servers on AWS (cluster type command; not run on AWS yet)
deploy/helm/              the Helm chart of on-prem installs (also inside the image: `lakedive-bench chart`)
Dockerfile                the one on-prem image: runner, site, MCP server, chart, Compose file
docs/                     the docs (also rendered at bench.lakedive.org/docs), benchmarks, funding, plans
.github/                  GitHub Actions workflows and issue forms (the hosted service)
.gitlab-ci.yml .gitlab/   GitLab CI and issue template of on-prem installs (written by `lakedive-bench setup`)
```

## Adding an engine or connector

1. Implement `Engine`, `RunningEngine` and `EngineSession` of [`engines/base.py`](src/ldbench/engines/base.py) and
   expose the engine as `ENGINE`. What an engine cannot do (plans, telemetry, profiles, ...) it leaves out of
   `capabilities`; results then say "not supported". Load tests need `concurrent_sessions`, `check-sql` needs `explain`.
2. Announce it in your own package, which can stay private, and install that next to ldbench:

   ```toml
   [project.entry-points."ldbench.engines"]
   myengine = "my_package.ldbench_engine:ENGINE"
   ```

   Its code runs with the rights of ldbench, so install only plugins you trust. Built-in names cannot be replaced.
   A built-in engine is a package in `src/ldbench/engines/` registered in `engines/__init__.py`.
3. Read the tables from the shared Iceberg REST catalog (`stack.STACK`). Trino writes them. Another table format
   needs a loader for it in `dataset.py`.
4. Run `ldbench engines list` and `ldbench engines check <name>` (starts the engine, checks types, errors, cancel,
   several sessions at once and stop), then a run config with `engine: <name>` on one of its `targets`.
   The site's release history takes targets whose `source` has the `kind` `release` or `pypi` and whose version is only
   numbers, such as `2.0.1`.
5. Add overrides only for queries that cannot be translated or need another form, each with a `-- reason:` line: in
   the directory the plugin names in `overrides_dir`, or `benchmarks/<b>/overrides/<name>/` for a built-in engine.
   If the engine cannot answer a query correctly in any form, write a file with only comments and the line
   `-- not supported: <why>`: the query is then reported as an error with that text and never runs.
   `ldbench check-sql -b <b> -t <version> --engine <name>` plans every query on empty tables, which Trino creates, and
   shows the queries that still need an override.

## Adding a private benchmark package

You can run your own private queries (on your own tables or on the tables of a built-in benchmark) without modifying
this repository. Package a benchmark directory with the same layout (`benchmark.yaml`, `queries/`, optional
`descriptions.yaml`, `schema.yaml`, `overrides/<engine>/`) and announce it through the `ldbench.benchmarks` entry-point
group:

```toml
[project.entry-points."ldbench.benchmarks"]
mydashboards = "my_package.ldbench_benchmarks:BENCHMARK_DIR"
```

- **Reuse existing tables:** set `dataset: ssb` (or another benchmark name) in `benchmark.yaml` to reuse that
  benchmark's tables, schema, layouts, scale factors and built dataset without generating or loading anything twice.
- **Check installation:** `ldbench benchmarks list` shows every built-in benchmark and installed plugin (broken plugins
  are listed with their error and do not hide the others; built-in names cannot be replaced).
- **Privacy boundaries:** hosted requests (`request.py`), `ldbench gate --confirm` and public publishing
  (`ldbench publish`) only allow built-in benchmarks. Use `ldbench publish-private-site` to publish private benchmark
  runs; `result.json` records the benchmark's title, disclaimer and query descriptions so reports and the private site
  build even on machines where the plugin package is not installed.

See [docs/how-to.md](docs/how-to.md#private-benchmark-packages) and the example package in
[`tests/plugins/acme-benchmarks/`](tests/plugins/acme-benchmarks/).

After changing benchmark definitions, regenerate `docs/benchmarks.md` with
`uv run python scripts/make_docs.py` (and `scripts/make_generated_schemas.py` after changing a data generator).
[AGENTS.md](AGENTS.md) describes the conventions for working on this repository.
