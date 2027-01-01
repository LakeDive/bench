# AGENTS.md: working on and with ldbench

This file is for anyone (people and coding agents) who changes this repository or uses it to benchmark Trino.
Read it before editing; the README is the user-facing overview, `docs/how-to.md` the user guide and
`docs/benchmarks.md` (generated) the reference of every benchmark, table, layout, query and tag.

## What the project is

ldbench runs analytical benchmarks against any Trino build (release, image, fork branch, pull request) on
Apache Iceberg tables in a local or external S3 + Iceberg REST catalog stack, and reports per-query wall time,
CPU, planning time, input bytes, memory, plans and result correctness with bootstrap confidence intervals.

Principles every change must keep:

1. **Canonical queries are the source of truth.** Benchmark queries are the official generator output (TPC-H,
   TPC-DS, ClickBench) or, for ldbench's own benchmarks, the checked-in SQL files. An engine that cannot run a
   query gets an override file with a `-- reason:` line (or only `-- not supported: <why>`); never edit canonical
   files to make an engine pass. Trino runs the files byte for byte; other dialects get them translated by SQLGlot
   at run time.
2. **Requests only pick reviewed names.** Cluster profiles, presets, variants and access control profiles live in
   `src/ldbench/profiles/` and are added by pull request. Nobody passes Trino properties, worker counts or
   shell text through a request. Requests run only built-in benchmarks (`benchmarks.builtin()`) and the engines in
   `request.ENGINES`; an installed engine or benchmark plugin is code/data of whoever runs ldbench and must never be
   reachable from a request, `gate --confirm`, or public `publishing.publish_run`.
3. **Untrusted input never reaches a shell.** Workflow inputs and issue text go to Python through environment
   variables and are validated (`request.py`, `jmh.py`) before anything is built or run. In workflows, never
   interpolate `${{ inputs.* }}` into `run:` scripts; pass them through `env:`.
4. **Code nobody reviewed runs untrusted.** Auto-approved requests (cluster profiles with `auto_approve: true`,
   all JMH issue requests) run in jobs with a read-only token and no secrets that never save shared caches or push
   images (`bench-job.yml`, `jmh.yml`). Anything a run produces is data: check it before using it in a path or a
   command, and keep jobs with write access free of fork code. The measurement job reports progress only to the
   LakeDive server (`/api/progress`) with a random per-run token that the trusted plan job registered through
   OIDC; that token can write the run's own progress and nothing else. Never give that job a GitHub token or
   OIDC (`id-token: write`).
5. **Measure fairly.** One fresh cluster per configuration (target x variant x layout), the same warmups and
   repetitions for everyone, rounds that alternate targets (with optional `reverse_rounds: true` to reverse the
   order in every second round for normal runs and load tests, shown per round in the report), query plans captured
   after the last timed execution by default (`plans_timing: after`), preparation (builds, datasets) before the
   first measurement, and a warning above the table whenever effective CPU, memory, server count, table data or
   load settings differ. All targets read the same Iceberg snapshot.
6. **Deterministic data.** Generated data (`hiergen.py`, `loggen.py`, `ssbgen.py`) uses numpy's seeded generator; the
   generator section of `benchmark.yaml` is stored in the dataset manifest, so changing it (seed, sizes,
   `version`) rebuilds the dataset. Bump `generator.version` (ssb: `generator.star.version`) when you change generator code.
7. **Say what is not standard.** Layouts that are not a published setup need a `basis:`; benchmark-level engine
   settings (`overrides:`) are recorded in every result and must be explained in a comment.

## Repository map

```
src/ldbench/
  cli.py                 click commands (ldbench ...)
  request.py             request model + validation (issue form, workflow form, JSON)
  runconfig.py           run config model: targets, variants, overrides, access control, query selection
  prepare.py             `ldbench prepare` (--list, --from-dir), shared package cache ($LDBENCH_HOME/cache/packages/),
                         and offline pre-flight verification (`--offline` / `LDBENCH_OFFLINE=1`) before any engine starts
  runner.py              open_configuration() (one fresh cluster per configuration, sessions per user, telemetry,
                         cluster profile; shared by every run kind), measure_query(), plan capture, result.json
  timeuse.py             `time_use` in result.json: clocks that give every moment of a run to one part
  cpumeter.py            external cgroup v2 CPU meter (`engine_cpu_ms`, idle CPU rate, per-role breakdown, fail-closed
                         identity/limit/OOM checks); `engines/_cpumeter.py` is the stdlib-only parser + read-only server
  profiling.py           optional profile pass (async-profiler, JMX, query profiles)
  telemetry.py           background sampler (jmx catalog, system.runtime.queries) -> telemetry[] in result.json
  clusterprofile.py      what a cluster shows about itself (+ what the user provides), diffs between runs
  load.py                concurrent executor (closed loop: users; open loop: replay), load mode, level summaries
  replay.py              audit-table window -> read-only jobs (filters, SQL check, impersonation), replay runs
  sqlgroups.py           literal-free SQL templates and per-group cost
  login.py               login keys of a cluster section, bearer tokens (every request with a token goes through
                         TokenAuth: bound to the cluster's address, cleaned out of responses)
  external.py            discovery and data loading of an existing cluster; runs through runner.measure_query
  dataset.py             generate / download raw Parquet -> staging -> Iceberg CTAS, empty tables, manifest
  hiergen.py loggen.py   data of the hierarchy and logistics benchmarks
  ssbgen.py              the star schema of the ssb benchmark, derived from TPC-H tables
  tags.py                query tags derived from the SQL (sqlglot) + manual tags from benchmark.yaml
  jmh.py                 JMH comparisons of two builds
  masking.py             secrets out of recorded configuration (result.json is published)
  queryprofile.py        the common query profile: finish, check, cut, read; fields in query_profile.schema.yaml
  findings.py            what stands out in a query profile (rules and thresholds), computed when the site is built
  validate.py stats.py   answer checks, fingerprints, bootstrap ratios
  gate.py                regression gate: one result.json -> exit 0 pass, 1 regression, 2 can't tell; --confirm re-run
  report/ site.py        Markdown + HTML reports (report/loadreport.py: load and replay, resource groups, load.json
                         and CSV exports), results site (load runs in data/runs.json, runs/<id>/load.json + CSV)
  publishing.py          publish a run into the results branch (listed or unlisted): GitHub workflow and GitLab bot
  private_site.py        private GitHub install: its workflows and form (templates/github-*.yml), who may start a
                         run, publish to its own results branch, the site as a Cloudflare Worker behind Access (templates/private-site/worker.mjs),
                         with the read-only `/mcp` (`siteMcp` in mcp/src/index.ts); --aws: templates/github-aws*.yml
  private_publish.py     the same site from a computer (`ldbench publish-private-site`): private results, build (or
                         `--dry-run --offline` with pre-installed node_modules), pre-deploy Access policy check and
                         built-site scan (`site_scan.py`), compare with what is deployed, deploy with the locked
                         wrangler (`templates/private-site/wrangler`), post-deploy check of every path kind
  site_scan.py           pre-deploy scan of every built file (incl. compressed) for keys, tokens, passwords, AWS
                         account IDs, private addresses, e-mails, home folders and `--forbid-words`; never prints values
  sqlcheck.py            plan every query on empty tables, with any engine that has `explain`
  stack.py               SeaweedFS + Iceberg REST catalog (docker compose, processes) or an external stack (its
                         credentials, what results may show of it)
  storageproxy.py        optional proxy between engines and storage: HAProxy for local storage (templates/storage-proxy*,
                         counting or simulated latency in profiles/storage/), and s3proxy.py (pure-stdlib re-signing
                         S3 counting proxy) for external S3 / command clusters
  s3proxy.py             pure-stdlib re-signing AWS SigV4 S3 counting proxy (read-only single bucket/prefix, loopback
                         control port, temporary credential renewal) for external stacks and command clusters
  kube/                  cluster type kubernetes: Helm release per configuration, namespace stack, OPA, port-forwards;
                         charts/ holds the vendored Trino chart
  command_cluster.py     cluster type command: deploy, restart and teardown scripts of a profile, signals, retries
  opa.py                 OPA beside an engine, on every type of cluster; for Trino and for plugins that ask OPA
  images.py procs.py     process runtime: images unpacked without docker, run as processes (no-container hosts)
  colab.py               run a request on a Google Colab runtime (Colab CLI) and fetch the results
  engines/               engine interface (base.py), built-ins and entry-point plugins (__init__.py), the checks of
                         `ldbench engines check` (conformance.py)
  engines/trino/         target resolution and source builds (target.py), version profiles (profiles.yaml,
                         config.py), engine start (__init__.py), profiler, query info -> query profile
                         (queryprofile.py), opa/default.rego
  engines/_process.py    engines that are a Python library: packages from PyPI, the process and its limits, sessions,
                         restarts; _worker.py is the side in that process and imports only the standard library.
                         On a command cluster: _remote.py is the client, _service.py runs on the server, _child.py is
                         what both share with _process.py; _child.py and _service.py import only the standard library
  engines/duckdb/        installs, settings list (__init__.py); DuckDB's part in the process (worker.py)
  engines/datafusion/    installs, SQL dialect, the files of the tables, settings list (__init__.py); DataFusion's part
                         in the process (worker.py); its operators as a query profile (queryprofile.py)
  benchmarks/<name>/     benchmark.yaml, queries/{any,sfN}/, answers/, overrides/<engine>/, variants/,
                         descriptions.yaml, schema.yaml, opa/ (policy)
  profiles/              clusters/*.yaml, presets.yaml, variants/*.yaml, access/*.yaml, load/*.yaml, storage/*.yaml
scripts/                 make_docs.py, make_generated_schemas.py, query generation, ClickBench import
.github/workflows/       ci, benchmark (+ bench-job), issue-benchmark, issue-jmh, sweep, by-tag, jmh, release-watch,
                         site, source-build
deploy/kubernetes/       access/ (grant.sh, rbac.yaml: the namespace service account), cluster.yaml (example)
deploy/aws-ec2-k3s/      example scripts and profile template of a command cluster on AWS (not run on AWS yet)
docs/                    how-to.md, install.md, upgrade.md, profiles.md, ai-agents.md, benchmarks.md (generated),
                         query-profile.md (field tables generated),
                         funding.md, research-and-plan.md; the site's /docs renders the ones listed in
                         web/bench/src/docs/pages.ts
```

## Development setup and checks

```bash
uv sync --extra dev                          # Python deps + ruff/pytest
uv run ruff check src scripts tests          # lint (line length 110); must pass
uv run pytest -q                             # the small unit tests in tests/
uv run ldbench profiles check              # workflow and issue form choices match the profiles
uv run python scripts/make_docs.py           # regenerate docs/benchmarks.md and the fields in query-profile.md
uv run python scripts/make_generated_schemas.py   # after changing hiergen.py / loggen.py / ssbgen.py tables
uv run ldbench check-sql -b <benchmark> -t latest [--access-control opa-batched] [--engine duckdb]
LDBENCH_TEST_STORAGE_PROXY=1 uv run pytest -q tests/test_storage_proxy.py   # after storage proxy changes: real servers
```

`tests/` holds a few unit tests (feature manifest, process runtime); most behavior has none. CI runs lint, the unit
tests, `profiles check`, the docs check and `check-sql` for every benchmark (with Trino, DuckDB and DataFusion, and
logistics with access control).
Verify behavior changes by running the affected benchmark on a real Trino (below) and
reading `summary.md` and `result.json`.

### Running locally without touching shared state

Docker and uv are required. `LDBENCH_HOME` (default `./.ldbench`) holds the stack state, datasets, engine
work directories and caches; point it elsewhere for experiments:

```bash
export LDBENCH_HOME=/tmp/bhome
uv run ldbench stack up
uv run ldbench dataset build -b hierarchy --sf 1      # ~1 min; logistics ~2 min; TPC-DS SF1 ~2 min
uv run ldbench compare 484 -b hierarchy -q quick --warmup 0 -n 1 -o /tmp/bhome/results
```

Fixed names and ports: one Trino at a time (`ldbench-trino`, host port 18080), OPA `ldbench-opa`, storage on
18333, catalog on 18181. A second run, `check-sql` or dataset build while a run is going kills the first
cluster. Long commands (dataset builds, runs, source builds) belong in the background with their output in a
log file.

## How things are done

### A benchmark (`benchmarks/<name>/benchmark.yaml`)

Keys: `name`, `title`, `disclaimer` (report footer), `spec`, `tables`, `queries`, `scale_factors`, `answers`
(official answer sets), `generator` (`tool: tpcgen-cli` with `base`/`base_tables`/`hierarchies`/`star`, `tool:
download`, or `tool: ldbench` with `module` and `empty_tables`), `staging` (custom raw DDL / load SELECT),
`subsets` (named query lists such as `quick`), `default_layout` + `layouts` (per-table partitioning, sorting,
bloom filters, row group size, `analyze`), `overrides` (engine settings the benchmark needs: `config`,
`session`, `catalog`, `jvm`), `user_queries` (run a query as other users: ids `<query>_<user without bench_>`,
`requires: opa`), `access_control` (`opa: {policy: opa/trino.rego}`) and `tags` (manual tags per query).

To add one: write the yaml, the queries (one file per query, a `--` comment at the top saying what it does and
its join count), `descriptions.yaml` (from the comments), `schema.yaml` (columns for `check-sql`), register it in
`.github/workflows/{benchmark,sweep,ci}.yml`, the issue form and the cluster profiles' `scale_factors`, then
`make_docs.py`, `check-sql` and a real run.

External packages can also add private benchmarks through the `ldbench.benchmarks` entry-point group (example:
`tests/plugins/acme-benchmarks`, listed by `ldbench benchmarks list`). A plugin cannot shadow a built-in name, broken
plugins are reported without hiding others, and `dataset: <other>` reuses another benchmark's tables, schema, layouts,
scale factors and built Iceberg dataset. `request.py`, `gate --confirm`, `scripts/make_docs.py` and public publishing
(`publishing.publish_run(..., private=False)`) accept `benchmarks.builtin()` only; `private_publish.py` /
`private_site.py` pass `private=True`. Plugin runs record their title, disclaimer, query descriptions and tags in
`result["benchmark"]` (`benchmarks.result_metadata`), so `report/` and `site.build_data` render them even without the
plugin package installed.

### Queries

- Trino SQL, one statement per file (several statements separated by `;` run in one session, e.g. a `CREATE
  VIEW` followed by the query).
- Deterministic results: total `ORDER BY` (tie-breakers) before `LIMIT`, no `now()`, no `random()`.
- In `WITH RECURSIVE`, every CTE of the list needs a column alias list, outer joins and set operations are
  limited in the step, and the recursion depth is fixed by `max_recursion_depth` (the step is expanded that many
  times whatever the data). Keep recursive CTEs read once where possible: each reference is expanded again.
- A query may not exceed 150 stages by default (`query.max-stage-count`), e.g. a `UNION ALL` of 200 tables.

### Tags

`tags.py` derives tags from the SQL; benchmark.yaml `tags:` adds what the SQL cannot show (`point-lookup`,
`wide-table`, `many-tables`); user queries that need access control get `authorization`. A new tag goes into
`TAGS` with its meaning. Check with `ldbench tags` and `ldbench queries -b all -t <tag>`.

### Profiles (reviewed choices)

- `profiles/clusters/<name>.yaml`: runner label, cluster (`docker` / `process` / `command` / `external`, workers),
  `auto_approve` (issue requests start without a maintainer, as untrusted code; only for free runners),
  `remote` (`{kind: colab, high_mem}`: run on a Colab runtime, see colab.py), resources,
  `scale_factors` per benchmark, `access_control` (which access control profiles it can run), `max_targets`.
- `profiles/variants/<name>.yaml`: a list of variants with `config` / `session` / `catalog` / `jvm` overrides and
  optionally `access_control` (`none` or a profile), e.g. `access-control.yaml`.
- `profiles/access/<name>.yaml`: `family` (what queries name in `requires:`), `engines`, and the Trino
  `access-control.properties` with `{opa_url}`.
- Profiles of an existing cluster (`cluster.type: external`) run the target `external`; `password_env` names the
  variable of the login's password, `token_env` / `token_file` those of a bearer token (`login.py`; exactly one,
  never the secret itself). The workflow passes the `TRINO_PASSWORD` and `TRINO_TOKEN` secrets to trusted jobs only. A
  `replay:` section (`tables`, `format`, `identity`, `timeout`, `drain_timeout`, `store_sql`, optional `cluster` of the
  audit table) lets requests replay those audit tables.
- `profiles/load/<name>.yaml`: a load test requests can pick (`load_preset`): `users` levels, `duration`, `ramp`,
  `think_time`. A cluster profile allows load tests only with a `load:` section (`max_users`,
  `max_users_by_benchmark`). Variants may set `resource_groups` (the JSON of the file-based manager; docker and
  process clusters only).

- `profiles/storage/<name>.yaml`: a delay profile of the storage proxy (`first_byte_ms` percentiles 0 to 100,
  `bandwidth_mib_s` per request, `seed`, and `source`: where the numbers come from). Only run configs and
  `--storage-delay` pick it; it is not a request choice.

After adding one that requests can pick, update the choices in `.github/workflows/benchmark.yml` and the issue form and run
`ldbench profiles check`.

### Settings precedence

Benchmark `overrides` < target overrides < variant overrides; `jvm` options replace the image's `jvm.config` line
with the same option name. Everything effective is recorded in `result.json` and differences between
configurations are listed in the summary.

### Engines

`engines/base.py` is what the core calls: `resolve(spec)`, `start(...)` returning a running engine, and its
`session(schema, props, user)`, which executes SQL and reports stats. Everything else is a capability with a hook
(`CAPABILITIES`): the core checks the capability, never the engine's name, and records what is missing as
`not_supported`. Trino, DuckDB and DataFusion are built in, requests only run Trino (`request.ENGINES`); other packages add
engines through the entry-point group `ldbench.engines` (example: `tests/plugins/acme-engine`). Unknown metrics
stay out of the results, never 0.
The release history on the site (`site._release`) has a series per engine, machine class, benchmark, scale factor and
layout. Trino's versions are numbers there, those of other engines texts such as `2.0.1`. Data without `engine` is Trino's.
A query profile ([docs/query-profile.md](docs/query-profile.md)) is published: names of tables and columns are fine; SQL,
constants, values of the data, users, hosts and storage locations are not, also not in its error texts.
Load tests need the capability `concurrent_sessions`, `check-sql` needs `explain` (`engines.need`): all three
have both. An engine that is a Python library builds on `engines/_process.py`. One that has to know the tables before it
starts has the hooks `prepare_tables` and `tables_changed`. Changing the interface: update `conformance.py` and the
fake engine with it. A new command belongs in `test_a_plugin_goes_through_every_command_and_report`, which runs the
fake engine through every command and report.
An engine with the capability `command` gives the scripts `LDBENCH_ENGINE` and `command_cluster.sizes()`. A loop over
configurations calls `command_cluster.tear_down_unused()` before each one (`TimeUse.next()` and `storageproxy.run_count_pass()`
do), so that no paid servers wait for something else.
An engine plugin that supports `storage_proxy` (`--storage-requests`, `--storage-delay`) must declare `"storage_proxy"`
in `capabilities` and configure its S3 endpoint/credentials/path-style/TLS in `start()` from
`stack.engine_s3_config(host=...)` (or `stack.engine_s3_endpoint()`) so reads go through the proxy when active.
Package builds embed the ldbench commit via `hatch_build.py` (`_build_info.py`); `_harness_info()` only queries `git`
when running from the `lakedive-bench` checkout root itself (never a surrounding repository).

What only works with Trino, and why:

| what | why |
|---|---|
| writing datasets (`dataset.py`), also the empty tables of `check-sql` | all engines have to read the same files, and one writer gives the same layouts every time |
| replays | the audit table is that of a Trino cluster, and its queries are Trino's SQL |
| JMH | the benchmarks are in Trino's own test sources |
| `colab.py` | it runs requests, and it builds and checks the Trino images for them |
| requests (`request.ENGINES`) | the hosted service only runs reviewed engines, never a plugin |
| the settings in a benchmark's `overrides:` | they are Trino's settings; other engines get none, and the result says so |
| `discover`, `ldbench external` | both speak Trino's protocol: `discover` asks a coordinator for its version, nodes and hardware, `external` also loads the data with Trino's SQL (`external.py`) |
| `images list`, `images mirror` | they list container images; DuckDB and DataFusion come as packages from PyPI |
| `sweep`, `targets releases` | they go by Trino's release numbers |

These are capabilities (`CAPABILITIES`): the core asks for them, and another engine can have them. Why only Trino does
today:

| capability | why |
|---|---|
| `external`, `kubernetes` | they need a server that is reached over the network. DuckDB and DataFusion are libraries: they run in a process next to ldbench, or with `command` on a server where your scripts start `engines/_service.py` |
| `cluster_profile`, `telemetry` | they read the settings and the state of a cluster from its coordinator; a process has its settings in `effective_config`, and nothing outside of it that could be asked |
| `cpu_profile` (flame graphs) | async-profiler attaches to a JVM |
| `access_control` | `opa` and `opa-batched` in `profiles/access/` start OPA with policies for Trino's access control plugin; other engines use `rules` (a plugin with this capability; DuckDB and DataFusion have no access control) |

`gate --confirm` repeats what a file says, so the engine must be built in, never a plugin (`gate._RERUN_ENGINES`).
DuckDB and DataFusion are only repeated at an exact release whose files have the recorded hashes. They are compared
before any of the files runs (`recorded` in `_process.py`).

## Using the benchmark system

| goal | how |
|---|---|
| compare a change to its base | `ldbench compare pr-base:N pr:N -b tpcds` or an issue request |
| pass or fail in CI | `ldbench compare ... --rounds 2 -n 5`, then `ldbench gate results/<run_id> --confirm` on the same machine |
| fast feedback | `-q quick` and preset `quick`; or a regex `-m 'avg\s*\('`; or tags `-q tag:window` |
| one kind of query everywhere | `ldbench queries -b all -t point-lookup`; workflow `by-tag` |
| data layout effects | `--layout date-partitioned` (several layouts in one request) |
| settings effects | `--variants profiles/variants/<x>.yaml` |
| access control cost | `-b logistics --variants src/ldbench/profiles/variants/access-control.yaml` |
| recursive / many-join planning | `-b hierarchy` |
| a function or operator | `ldbench jmh BASE HEAD -m <module> -b <JMH regex>`; anyone: JMH issue form or MCP `open_jmh_issue` |
| where time goes | `profile_mode: true` (flame graphs, operator summaries); issue form **Profile mode**; MCP `open_benchmark_issue(profile_mode=true)` then `get_run_profiling(share_token=...)`, `get_query_profile(share_token=..., query=...)` |
| how much of a run is not queries | `time_use` in result.json (docs/how-to.md "Where the time of a run goes"); `ldbench compare --no-plans` |
| many releases | `ldbench sweep --every 10` |
| S3 requests per query | `ldbench compare ... --storage-requests`: `storage_requests` in result.json, table in summary.md |
| effect of slow object storage | `ldbench compare ... --storage-delay s3-standard`; the result is marked as simulated |
| behavior under concurrent users | `ldbench load 484 -b tpcds --users 1,4,16` (`--engine NAME` for another engine); issue form **Load test**; MCP `open_benchmark_issue(load_preset=...)` |
| resource group tuning | `ldbench load ... --variants profiles/variants/resource-groups.yaml`; replay with `--resource-groups-file` |
| a window of a cluster's queries | a request with **Replay audit table** on a profile with `replay:`; `ldbench replay plan` / `run --profile` |
| runs of the same work side by side | site: Runs of this workload; `ldbench report --workload <id> [--label L]`; MCP `compare_configs` |
| a Kubernetes namespace someone granted | `deploy/kubernetes/access/grant.sh` (admin), a profile with `cluster.type: kubernetes` or `--cluster deploy/kubernetes/cluster.yaml`; docs/how-to.md "Running on Kubernetes" |
| servers that your own scripts start | a profile with `cluster.type: command`; docs/how-to.md "Servers that your own scripts start" |
| on-prem / air-gapped | `ldbench images mirror`, `LDBENCH_IMAGE_REGISTRY`, `ldbench init-onprem --kubernetes-namespace`, `ldbench prepare CONFIG.yaml [--list \| --from-dir DIR]` then `run`/`compare`/`load` with `--offline` (`LDBENCH_OFFLINE=1`); docs/install.md, docs/how-to.md |
| raw data for your own analysis | `load.json` and `*.csv` next to `result.json` (`ldbench runs export`); MCP `get_run_summary` |

Reading results: on shared runners trust CPU time, input bytes, plan changes and the CPU-change list more than
small wall-time differences; a change counts only when its 95% interval excludes no change and it is at least
5%. Results of different machines or profiles are not comparable (the report warns).

## Pitfalls already found

- **Recursive queries and threads.** Trino expands a recursive CTE into one copy per level; a 30-level tree gives
  thousands of stages, and every task runs `task_concurrency` drivers on their own threads. With the default (the
  core count) back-to-back queries reached 30,000 threads whose stacks got a 10 GB container OOM-killed on a
  22-core machine. The hierarchy benchmark therefore sets `task_concurrency: 4`, `query.max-stage-count: 10000`,
  `max_recursion_depth: 29` and a 60% heap.
- **OPA without batching** fails `information_schema.columns` over about 1,000 tables with Trino's default HTTP
  client ("Max requests queued per destination 1024 exceeded"). This is a finding, not a harness bug.
- **Row filter scoping.** In `EXISTS (SELECT 1 FROM manifest m WHERE m.container_id = container_id)` the
  unqualified column resolves to `m`, so the filter filters nothing. Name the attribute key differently
  (`manifest_container_id`).
- **Staging timestamps.** The Hive staging catalog reads Parquet timestamps with millisecond precision; write
  generated timestamps as milliseconds (Iceberg stores them as `timestamp(6)`).
- **JMH and JDK 23+.** javac no longer runs annotation processors found on the classpath, so JMH generates no
  benchmarks (no `META-INF/BenchmarkList`) unless the build passes `-Dmaven.compiler.proc=full` (jmh.py does).
- **Google Colab cannot run containers.** dockerd starts only without a bridge, then overlay mounts fail and
  even `--network host` with vfs storage fails ("failed to create default sandbox: operation not permitted").
  Colab profiles therefore use the process runtime (`LDBENCH_RUNTIME=process`, `images.py`): same images,
  run as processes on loopback ports. Source builds happen on the GitHub runner; the VM gets the resolved
  targets (`LDBENCH_RESOLVED`) and never a GitHub token. Under the hierarchy benchmark (about 10,000 threads)
  the VM keeps running the queries, but starting any new process, including a notebook kernel or a `!` shell
  cell, can stall for minutes. That is why the driver polls with plain Python in the existing kernel. If the VM
  stops answering, the driver gives up and fetches the logs through the Jupyter contents API.
  Colab Pro allows three High-RAM CPU runtimes at once; `colab new` then answers "Allocation refused
  (precondition failed)" and the driver waits for a free one (Colab.new).
  mirror.gcr.io sometimes answers 429 for layers it does not have cached; images.py then fetches them from
  Docker Hub.
- **HAProxy drops log lines** when several threads write to the same file at once. The counting proxy therefore runs one
  thread, and `Proxy.requests()` compares the lines with HAProxy's own request counter: a mismatch is an error.
- **A cached file needs no request.** Trino's default file system cache keeps small files in memory, so
  `storage_requests` after a warmup can be empty; look at `first_execution`, or use a variant with the catalog property
  `iceberg.metadata-cache.enabled: "false"` (removing `cache-manager.config-files` is not enough, checked with 484).
- **DuckDB and Iceberg.** Releases before 1.5.4 return wrong rows without an error for tables ldbench writes (date
  range on month or date partitions, two filters on tables with several files), so they are refused
  (`engines/duckdb`, `MIN_VERSION`). Its `cpu_time` metric includes waiting for storage and is not CPU time. New
  entries in `SETTINGS` must not read files, load extensions or reach other hosts.
- **DuckDB's results in Python.** `fetchall` holds Python's lock, so sessions wait for each other; rows that are only
  counted are read as Arrow batches. 1.5 loses rows when `fetchmany` and Arrow read the same result. 2.0 has no
  statistics after `execute(...).to_arrow_reader()`, and `sql(...)` plans the query twice (`Session._count` in
  `engines/duckdb/worker.py`). Change `LAYOUT` when the content of a build changes, or old builds are used again.
- **DataFusion reads files, not Iceberg.** `prepare_tables` compares the files of the snapshot with those in
  the data directory, and the field IDs, names, types and order of the columns in every footer with the schema
  of the table. It refuses what differs, and delete files. The history of the schema is no check: old schemas
  can be removed from the metadata. Files without the ending `.parquet` would be left out without an error.
  Every table is a listing table of that directory; `listing_table_ignore_subdirectory` has to be off, or the
  files of partitions are left out without an error.
- **DataFusion and SQL.** It cuts a DECIMAL off when it becomes an integer, ignores NULL in `greatest` and
  `least`, and gives another number when an integer overflows, all without an error. `parse_float_as_decimal`
  makes `0.06` a DECIMAL as in Trino; without it, answers of TPC-H are wrong. But it does so with `1e0` too,
  which is a DOUBLE in Trino, so the dialect writes `CAST('1e0' AS DOUBLE)`. A DOUBLE that is compared with a
  DECIMAL becomes a DECIMAL (`benchmarks._refuse_by_type`). `test_answers_are_those_of_trino` has answers
  recorded from Trino: add a line for every function or type that a new query needs.
- **DuckDB and DataFusion on a server of their own.** `_service.py` puts its folder first in `sys.path`, where `duckdb` and
  `datafusion` are the folders of ldbench's engines, so never import it in a test: start it as a process. A statement
  keeps the storage keys it started with in all tested versions, also when a new secret or object store is set.
  Everything that ends the thread that reads answers must also end those who wait (`Process._read`): a reset
  connection once left them waiting for ever. Keep the images in `deploy/aws-ec2-k3s/common.sh` at every version of Python
  that ldbench supports.
- **DataFusion's threads and memory.** Some joins do not give their thread back while they have work: a cancel does not
  stop them, only the end of the process does (`Worker.wait_until_idle`), and with one thread per CPU they block the
  other sessions (`THREADS_PER_CPU`). They also ignore the memory pool, so the limit of the process is what protects
  the machine.
- **Image pulls** can hang on slow networks; `LDBENCH_TRINO_BASE_IMAGE` makes source and JMH builds use an image
  that is already local (only its JDK is used).

## Changing the repository

`main` is protected: every change, also from maintainers and agents, goes through a pull request.

1. Branch from an up-to-date `main` (`git switch -c <topic> origin/main`). Never commit to `main` directly.
2. Keep a pull request to one topic. Stage files by name; do not commit `.ldbench/`, results, `.kiro/settings/`
   or other local state.
3. Run the checks above that the change touches (at least `ruff`, `pytest`, `profiles check`; `make_docs.py` after
   benchmark changes; `actionlint` on changed workflows if you have it).
4. Open the pull request with what changed, why, and how it was verified (commands run, a benchmark run and its
   result). Say what was not tested.
5. The required checks (`lint` and every `sql-check` job) must pass. Merge with **squash**; the pull request title
   becomes the commit subject.
6. Changes to workflows, profiles (`src/ldbench/profiles/`) or anything that runs fork code get a second look at
   permissions and secrets: code nobody reviewed must not reach a job with write access (principle 4).

See [CONTRIBUTING.md](CONTRIBUTING.md) for the human-facing version.

- **Cluster stats endpoint.** `/v1/cluster` moved to `/ui/api/stats`, which needs Web UI authentication (401 with
  plain Basic auth or a header user). Telemetry reads the `jmx` catalog and `system.runtime.queries` instead.
- **Resource groups in JMX.** File-based groups export their limits and counters as
  `trino.execution.resourcegroups:name=<group>,type=internalresourcegroup` only with `jmxExport: true`. Running and
  queued per group come from `system.runtime.queries.resource_group_id`, which always works.
- **The sampler is a client too.** Its queries (source `ldbench-telemetry`) pass through resource groups and can
  take a slot of a group limited to 2; route them to a group of their own with a selector on the source.
  QueryManager's `runningqueries` includes the sampler's own query (subtracted).
- **JVM flags order.** `java.lang:type=Runtime` reports `inputarguments` in any order; the cluster profile sorts
  them, otherwise every run differs.
- **Replay statistics units.** The `lakedive-events` table stores `statistics_*` durations as doubles; they are
  read as seconds (`java.time.Duration` as Jackson writes it). Set `time_unit: ms` for a listener that writes
  milliseconds.
- **External clusters keep their settings.** Benchmark or variant `config` / `jvm` / `catalog` /
  `resource_groups` overrides cannot be applied to `cluster.type: external`; `open_configuration` keeps the session
  properties and records the rest as `overrides_not_applied` (hierarchy then fails with QUERY_HAS_TOO_MANY_STAGES
  unless the cluster allows more stages).
- **Drain timeout.** Open-loop jobs still queued in the pool when the drain timeout passes are recorded as
  `not_started` (Driver stop flag), running ones are cancelled; every scheduled job has an event.
- **Concurrent DDL.** Benchmark queries that start with a `CREATE VIEW` (several statements) are left out of load
  tests: concurrent users would create the same view.
- **The work of a load test.** With Trino alone every configuration has its own list of queries. With another engine
  all configurations share the queries that every one of them can run (`load.job_lists`). That list is part of the
  `workload_id` only when it differs from Trino's, so runs of the same work share an id across engines. Do not change
  how ids and query orders are made: published runs would no longer match new ones.
- **Outcome of a query under load.** `load._outcome` decides, never the engine's name: the time limit, then a cancel
  by the driver, then a restart while another query ran, then the `error_kind` that the engine set, else `error`.
- **Refusals, stop-early, distinct users and partial totals under load.** `summary.md`, `load.json` and `LoadView.tsx`
  show refused and failed counts and shares beside latency and mark levels whose refused/failed share exceeds
  `load.max_failure_share` (default `0.05`) as not comparable. `load.stop_early` (off by default) ends a level and skips
  higher user levels when refusals/failures reach `stop_early_share` (default `0.9` after `stop_early_min_executions` =
  20). `load.distinct_users` (`"one"`, `"per-user"`, or `N`) sets virtual user login names (`ldbench_u1`, ...) across
  all engines (Trino connects as that user; library engines in `_process.py` accept `user` and open an isolated session
  per virtual user). `LoadView.tsx` shows `"no cache"` only when `cluster_profile.discovered.caches_detected` was
  inspected, else `"not reported"`. `partial_totals` records `{covered, total}` whenever a level or SQL-group total
  covers only part of the executions. Load tests also record `dataset` and `datasets` (with each table's `snapshot_id`,
  matching `runner.py` including on external stacks), shown in `DatasetPanel` (`"not reported"` for older results) and
  flagged by `loadreport.dataset_state_diff` / `datasetStateNote` when compared runs read different table states.
- **Trino Helm chart and ldbench's files.** The chart mounts a ConfigMap on `/etc/trino`; subPath mounts of single
  files over it fail in runc ("not a directory"). `kube.trino_values` moves the chart's files to `/etc/trino-chart`
  and mounts a full `/etc/trino` (the image's files + ldbench's rendered ones) from a Secret. Each `secretMounts` entry
  declares its own volume, so names must be unique. The chart always writes `query.max-memory` (4GB) and `-Xmx8G`; that is
  why its files are not used.
- **Loader memory size.** The dataset loader sets `query.max-memory-per-node=5GB`; with Trino's 30% heap
  headroom and the image's 80% heap it needs at least 9 GB (default 10g; `--loader-memory` or `cluster.loader`).
  `dataset.check_loader_memory` refuses smaller values before starting the loader.
- **Engine check time limits.** Every statement, `explain()`, `query_profile()`, `cancel()` and `close()` in
  `engines/conformance.py` runs with a wall-clock time limit (`STATEMENT_TIMEOUT_S = 60`, `--timeout`). If a
  statement keeps running after `cancel()` (or leaves the session wedged), the `"cancel"` check fails, later
  checks are skipped, and the engine is stopped cleanly.
- **Quotas and Helm.** A ResourceQuota that refuses a pod does not fail `helm install --wait`: it waits out its
  timeout. `Kube.check_quota` compares the release's pods with the quota first.
- **Results are published.** Configuration goes into `result.json` only through `masking.py`, whose name rule is the
  only one (`clusterprofile.py` uses it too). Files of an image are named there, never copied: their settings can have
  any name. Shell commands and broken YAML become a hash with the names in them.
- **The namespace lock.** Change `ldbench-lock` only with `Kube._write_lock` (it names the `resourceVersion` that was
  read), and change the namespace only through `Kube.kubectl` / `Kube.helm`: they refuse once the run lost the lock.
  A killed run leaves a note in `.ldbench/kube-runs/`; `ldbench request cleanup` works from it.
  GitHub signals only a step's shell on cancel, so the shell must `exec` ldbench, and the clean-up step stops the run.
- **Trino and temporary S3 keys.** No Trino version has a property for a session token. Engines on an external stack
  get a long-lived pair or no keys at all (the SDK's default chain on their own machine); `stack._external_from_env`
  decides. `s3.auth-type` / `s3.use-web-identity-token-credentials-provider` are not needed: the default chain
  includes web identity.
- **An external stack is someone else's** (`stack.STACK.shared`): never drop, rebuild or delete there without
  `--force`, and pass results through `stack.mask_secrets` before writing them.
- **Command clusters and signals.** Python raises a signal's exception in the main thread, between any two steps, so
  the scripts and their bookkeeping run in threads (`command_cluster._in_thread`) and in sessions of their own (a
  terminal's Ctrl-C goes to the whole foreground group). Keep it that way: otherwise a cancelled run can lose the
  servers it just started.
- **Access control on a command cluster.** Scripts that ignore a file of the configuration give an engine without access
  control, and its answers look fine. So `opa.Server.expect_asked` and `Deployment._expect_no_opa` check it once per
  start, and a plugin that asks OPA has to call the first one too.
- **Stack chosen at run time.** A kubernetes profile picks the stack after import (`stack.configure`), so code must
  read `stack.STACK` / `stack.EXTERNAL` when it runs, never `from .stack import STACK`.
- **Parameters of the trino client.** `cursor.execute(sql, params)` binds `?` in text order; in a query that
  wraps a parameterized sub-query the outer conditions' parameters come first (replay.build_queries).

## Changing documentation

Update the README (overview, commands, automation table), `docs/how-to.md` (user guide) and this file when you
add a feature; regenerate `docs/benchmarks.md` with `scripts/make_docs.py`. Write plainly: what it does, how to
use it, what it costs or does not cover.
