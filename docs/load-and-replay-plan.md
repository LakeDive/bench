# Plan: load testing, workload replay and telemetry (issue #1)

## Status (branch `feature/load-replay`)

Implemented: phases 0 to 3, the cross-run report of phase 4, a resource group view (limits, running and queued
over time, time at the limit, queued and wall percentiles per group), `load.json` and CSV downloads, publishing
of load and replay runs on the results site (in `data/runs.json`, with `runs/<id>/load.json` and CSV files), and the
MCP tools (`get_run_summary`, `compare_configs` and `list_published_runs` handle load and replay runs).

Load tests and replays are requested, validated, run, published and shown like every other run, hosted or on-prem
(GitHub workflow or GitLab bot): the issue form and the site's request page have the load test and replay fields, a
cluster profile allows replays with a `replay:` section listing its audit tables, and the web/bench site shows them
in Runs, on the run page and in Compare. This replaces the earlier "replay only from the CLI" decision below.

Verified on Trino 484: load runs on tpch and logistics (OPA user queries), resource groups vs none, load and
benchmark runs on an external cluster, profile mode with telemetry, and replays of a local audit table in the
`lakedive-events` layout (duplicates, writes, mislabeled writes, EXECUTE, pass-through functions, harness and
replayed rows, another cluster). Not verified: impersonation on a cluster with authentication (the local cluster
has none, so the header user is used directly).

Today every query runs alone, one after another, so results cannot show queuing, resource-group limits, memory
contention, GC pauses or spill under real traffic. This plan adds:

- **telemetry**: a background sampler that records cluster state during any run;
- **load**: N concurrent users running benchmark queries (hosted and on-prem);
- **replay**: a time window of real queries from a Trino audit table, started at their original times (on-prem only);
- **cross-run comparison**: every run of the same workload side by side, with the cluster profile of each.

All four reuse the run config, targets, variants, cluster types, access control, sessions and `result.json` of
the benchmark runs.

## Run config

```yaml
benchmark: tpcds                 # load only
scale_factor: 10
targets: [...]                   # or cluster: {type: external, url: ..., password_env: TRINO_PASSWORD}
variants: [...]                  # e.g. resource-group or memory settings under the same load
telemetry: {interval: 5s}
annotations:                     # also CLI flags and the on-prem issue template
  name: adhoc-rg-v2
  notes: "raised hardConcurrencyLimit of adhoc to 40"
  labels: [rg-v2, fs-cache-on]
  resource_groups: resource-groups.json   # file, stored with the run
  catalog_config: [iceberg.properties]    # files; secret-looking keys are masked
  caching: "alluxio fs cache 200GB/worker"

load:
  users: [1, 4, 16, 32]          # levels, increasing, on the same fresh cluster
  duration: 5m                   # per level, after a ramp-up
  queries: quick                 # same selection as today: subsets, tag:x, ids, match
  mix: {tag:point-lookup: 80, tag:aggregation: 20}   # optional weights
  think_time: 0s
  seed: 1                        # each user gets its own seeded query order

replay:
  source: {table: lake.audit.trino_events, format: lakedive-events}
  from: 2026-11-29T10:00:00Z
  to:   2026-11-29T11:00:00Z     # at most 1 hour
  filters:
    trinonames:      {include: [prod-a]}           # optional; also serveraddresses, environments
    sources:         {include: [superset, tableau], exclude: ["^airflow-"]}
    users:           {exclude: [svc_backup]}
    query_types:     [SELECT, EXPLAIN, DESCRIBE]   # can only be narrowed
    states:          [FINISHED, FAILED]
    error_types:     [USER_ERROR]
    catalogs, client_tags, resource_groups, min_wall_time: 1s
  speed:      [1, 1.5, 2]        # levels: arrivals compressed in time; speed >= 1
  multiplier: [1, 2]             # levels: every query sent k times with a seeded jitter
  identity: impersonate          # or single-user
  drain_timeout: 10m
  store_sql: hash                # none | hash | text
```

Filters are include/exclude lists or regexes and go into the source query as parameters.

## Shared code

| module | role |
|---|---|
| `runner.open_configuration()` | Starts a fresh cluster for one target x variant x layout, keeps one session per user, stops it. Used by `runner`, `profiling`, `load`, `replay`. `external.py` moves onto `cluster.type: external` and loses its own loop. |
| `engines/trino.TrinoSession` | Principal different from the user (impersonation), `source`, `client_tags`, `roles`, time zone, client info, catalog and schema per query, streaming fetch that counts rows, cancel. |
| `telemetry.py` | Sampler thread; always on in load and replay, `--telemetry` for benchmark runs. |
| `clusterprofile.py` | Discovers the cluster profile and merges what the user provides. |
| `load.py` | One executor for both modes: a closed loop (load: each user starts its next query when the last one ends) or an open loop (replay: each query starts at its time). One event per execution. |
| `replay.py` | Audit-table readers (format presets), filters, read-only check, identity pre-flight, schedule. |
| `sqlgroups.py` | Normalizes SQL into templates and aggregates per group. |
| `stats.py` | p50/p90/p95/p99 with bootstrap intervals, throughput, per-window aggregates. |

## Telemetry

Every 5 s, from its own session tagged `source=ldbench-telemetry` (left out of all statistics and replay sources):

- one `UNION ALL` over the `jmx` catalog: QueryManager (running, queued), ClusterMemoryManager and the general pool,
  resource groups (running, queued per group), per node OperatingSystem CPU, heap, GC count and time, spiller;
- `system.runtime.queries` counted by state;
- `/ui/api/stats` (`/v1/cluster` before it moved) when it answers; it uses Web UI authentication;
- the client's own CPU, so a saturated load generator is visible.

What is missing (no `jmx` catalog, no permission) is recorded; the sampler never fails the run. Output:
`telemetry[]` per configuration in `result.json`.

## Cluster profile

`cluster_profile` in every run; each field records `discovered` or `provided`.

Discovered: version, environment, nodes (`/v1/info`, `system.runtime.nodes`); per node cores, memory and JVM flags
(`java.lang:type=Runtime`, `OperatingSystem`); memory pools; catalogs and connectors
(`system.metadata.catalogs`); every session property default (`SHOW SESSION`); the resource group tree with
its live limits (concurrency, queue size, soft memory limit, scheduling policy and weight from
`trino.execution.resourcegroups`), and the selectors when the database-backed manager's database is reachable as a
catalog; caches detected from which beans exist.

Provided (not readable from a running cluster): `config.properties`, catalog properties, file-based resource group
selectors, cache sizes, notes and labels. `ldbench runs annotate <run>` edits notes and labels afterwards.

## Replay

### Source: `lakedive-events`

| use | column(s) |
|---|---|
| window and arrival time | `createtime` (the table is partitioned by it) |
| duplicates | one row per `metadata_queryid` |
| cluster filter (optional) | `trinoname`, `context_serveraddress`, `context_environment` |
| identity | `context_user` (sent as the session user), `context_principal`, `context_originaluser`, `context_groups`, `context_enabledroles` |
| resource group selection | `context_source`, `context_clienttags`, `context_querytype`; `context_resourcegroupid` checks the group the replay landed in |
| session | `context_catalog`, `context_schema_`, `context_timezone`, `context_clientinfo` |
| read-only check | `context_querytype`, `iometadata_output_table` |
| baseline | `statistics_*`, `metadata_querystate`, `failureinfo_*` |

Required columns are checked against `DESCRIBE <table>` before reading; `trinoname` is optional. A different
table layout is a new mapping preset.

Not in the table: session properties (session property managers on the target still apply) and prepared query text
(`EXECUTE` statements are skipped and counted).

### Read-only, three layers

1. Source query: `context_querytype IN ('SELECT', 'EXPLAIN', 'DESCRIBE')` and `iometadata_output_table IS NULL`.
2. sqlglot on every statement: SELECT, WITH, VALUES, TABLE, SHOW, DESCRIBE and EXPLAIN of those only; no
   `EXPLAIN ANALYZE` of writes, CALL, SET, USE, DDL, DML or pass-through table functions (`system.query`).
3. Recommended: a read-only service account.

Every skipped query is counted by reason.

### Timing, identity and safety

- The window is at most 1 hour and speed is at least 1, so a replay never runs longer than an hour plus the drain.
- Open loop: each query starts at `start + (createtime - from) / speed`; start lag is recorded per query.
- `impersonate`: the service account logs in, `context_user` is the session user, so OPA and resource groups see the
  original identity. A pre-flight runs `SELECT 1` per distinct user; failures are listed, their queries skipped or
  the run fails (`strict`). The timeout is capped.
- Every replayed query gets the client tag `ldbench-replay=<run_id>` (selectors match on a subset of tags, so group
  selection is unchanged); rows with this tag are left out of later replay sources.
- `ldbench replay plan` runs nothing: counts, what each filter removed, the original concurrency curve, the top SQL
  groups, and a warning when the window has more than one server address or environment.
- Limits: tables may have changed since the window, so row-count differences are reported, not errors;
  `current_date`-style expressions drift.

### Comparison with the original

Per query: replay / original wall time, newly failing queries, row-count differences. When the target is not the
cluster the window was recorded on, the comparison is still shown side by side with a "different cluster" note.

## Load

Closed-loop users on benchmark datasets. User queries of a benchmark (e.g. logistics `bench_*`) run as their user,
so OPA applies. Hierarchy under concurrency multiplies its thread count; load presets cap users there.

## Results

`result.json` adds: `run_config.kind` (`load` / `replay`), `workload_id`, `annotations`, `cluster_profile`,
`telemetry[]`, compact `events[]` (scheduled, started, ended, lag, user, group, status, error code, queued, wall,
CPU, peak memory, spill, rows) and a summary per configuration and level (QPS, percentiles, error and timeout rate,
peak CPU and heap, GC, spill, harness lag).

Answer to "can this cluster take this load": success rate, p95 ratio against the original, queue time growth and
harness lag at each level; speed and multiplier levels show the headroom, user levels the point where throughput
stops growing.

### SQL groups

sqlglot template (literals as `?`, `IN` lists collapsed, normalized case and whitespace), hashed into `group_id`.
Per group, from the log and from the replay: count, total and p95 wall, total CPU, max peak memory, input bytes,
spill, errors, share of CPU; ranked by CPU, wall or memory. Load mode builds the same tables per query id.

`store_sql: hash` stores individual queries as hashes and groups with their template (no literal values); `text`
stores full SQL.

## Cross-run comparison

- `workload_id`: replay = hash of source table, window and filters (plus a hash of the selected query ids to
  confirm); load = hash of benchmark, scale factor, layout, selection, mix, levels, durations and seed. Speed,
  multiplier and user levels are inside a run.
- `ldbench report --workload <id>` / `--same-as <run>` puts every run of the workload side by side, filterable by
  label, and lists the profile fields that differ between runs.
- Timelines: x = offset into the workload, one line per run for running and queued queries, CPU, heap, GC, latency.

## Where it runs

| mode | hosted (issue form, shared runners) | on-prem (CLI, GitLab bot, self-hosted) |
|---|---|---|
| load | yes: reviewed presets in `profiles/load/*.yaml`; cluster profiles set `max_users` | yes |
| replay | on profiles with a `replay:` section (none on the public site today) | yes; credentials only through `password_env` |

## Phases

| phase | scope | verification |
|---|---|---|
| 0 | `open_configuration()`, `external.py` on it, `TrinoSession` extensions | `compare` and `external` give the same `result.json` shape; real tpch SF1 run |
| 1 | `telemetry.py`, `clusterprofile.py` | hierarchy run; a cluster without `jmx` |
| 2 | `ldbench load`, `workload_id`, SQL groups per query, hosted presets | tpcds SF1 users 1/4/8; logistics with OPA |
| 3 | `ldbench replay plan` / `replay`, annotations, `runs annotate` | local Iceberg table in the `lakedive-events` layout from a load run, plus write statements that must be rejected |
| 4 | cross-run report, site charts, docs, `AGENTS.md` | site build |
