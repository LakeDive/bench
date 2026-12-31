# How to benchmark a change

You do not need to run anything locally. Everything happens on GitHub.

## 1. Open a benchmark issue

Go to **Issues → New issue → Benchmark request** and fill in the form:

| field | example (an `avg` optimization) |
|---|---|
| Baseline | `pr-base:12345`, or `github:trinodb/trino@<commit your branch started from>` |
| Change | `pr:12345`, or `github:you/trino@faster-avg` |
| Benchmark | `tpcds` (more `avg` variety than TPC-H) |
| Scale factor | `1` |
| Cluster profile | `gh-standard` |
| Repetitions | `standard` |
| Queries | `all` (or `quick` for a small subset) |
| Query filter | `avg\s*\(` (27 TPC-DS queries) |

**Table layouts** (pick one or more; every target runs on each): `unpartitioned` is the
published setup for every benchmark; TPC-DS also has the published `date-partitioned`. To see how
a Trino version deals with organized data, add ldbench layouts:

| benchmark | layout | what it tests |
|---|---|---|
| TPC-H | `date-sorted` | lineitem/orders sorted by date: min/max row-group pruning |
| TPC-H | `date-partitioned` | monthly partitions: partition pruning at planning time |
| TPC-H | `key-bloom-filters` | bloom filters on join keys, used by dynamic filters |
| ClickBench | `small-row-groups` | control: row groups of at most 100,000 rows only (sorted and bloom-filters use the same size) |
| ClickBench | `sorted` | ClickBench's primary key order: row-group pruning for CounterID / EventDate filters |
| ClickBench | `date-partitioned` | daily partitions: Q36-Q42 date ranges |
| ClickBench | `bloom-filters` | UserID / URLHash / RefererHash point lookups (Q19, Q40, Q41) |
| SSB | `date-partitioned` | monthly partitions of lineorder, found through the join with the date table |

**For fast feedback** set Queries to `quick` (a small subset per benchmark with one query per main
execution pattern, listed in [benchmarks.md](benchmarks.md)) and Repetitions to `quick`
(1 warmup, 3 measured runs). That is enough for a first impression of a feature; rerun with
Queries `all` and Repetitions `standard` or `thorough` before drawing conclusions.

**To test one kind of work** set Queries to tags, e.g. `tag:window` or `tag:point-lookup,tag:filter`
(any of them). Every query is tagged with what it does (aggregation, group-by, distinct, window, filter,
point-lookup, top-n, join, many-joins, outer / semi / anti joins, sub-queries, CTEs, recursion, set operations,
string matching, metadata, authorization, wide tables, many tables); `ldbench tags` and
[benchmarks.md](benchmarks.md) list them. Maintainers can run the tagged queries of *every* benchmark at once
with **Actions → by-tag**.

In the report, pick the metrics "Data files scanned", "Manifests skipped", "Bytes read from
storage" or "Input rows" to see the pruning, not only the time.

Accepted targets: a release (`484`), a published image (`image:ghcr.io/you/trino:tag`), a fork
branch or commit (`github:you/trino@branch`, or the GitHub URL of a branch or commit), a pull
request (`pr:N`) and its merge base (`pr-base:N`). Compare against the commit your change is
based on: a release contains hundreds of unrelated changes.

A bot comments what will run, or what is wrong (edit the issue to fix it).

**While it runs**, the bot keeps one "Benchmark started" comment current, about every two minutes: the link to the
workflow run, the phase (preparing, measuring, profiling, reporting), how many query runs are measured out of how
many (a percentage and a bar), the round, configuration and query, and a rough time left. The percentage covers
the measurements, not the builds and datasets before them. `get_my_benchmark_request` returns the same as
`status: running`, `workflow_url` and `progress`. GitLab requests get the same note from the bot.

The measurement sends its progress to the LakeDive server (`/api/progress`, the MCP Worker) with a random token
that a trusted job registered for that run alone through the CI's OIDC token, so the job that runs untrusted code
holds no GitHub credential for it; at worst it can report wrong progress for its own run. The server keeps the
token's hash and the latest progress per issue, and deletes them an hour after the run ends (eight hours at the
most). Another server: set the repository variable `LDBENCH_PROGRESS_SERVER`. On GitLab, set
`LDBENCH_PROGRESS_SERVER` to your MCP server; the `issue-bot` job's `id_tokens` registers the token.

## 2. It starts automatically on the free GitHub runners

**Auto-approved requests.** A request on a cluster profile with `auto_approve: true` (the free GitHub runner
profiles `gh-standard` and `gh-distributed`) starts as soon as the bot has checked it. Each person can have
`LDBENCH_AUTO_APPROVE_MAX_OPEN` (repository variable, default 3) such requests running at once, benchmark and JMH
requests together (their issues carry the label `benchmark: auto-approved` until they finish); beyond that the bot
says so, and editing the issue later starts it. Editing an auto-approved request runs it again.

Nobody reviewed the code of such a run, so it runs as untrusted code (`.github/workflows/bench-job.yml`): the
measurement job gets a read-only token and no secrets, pulls source builds from the image cache but never pushes
them, and restores the dataset and Maven caches but never saves them, so nothing it builds or writes reaches a
later run. Its results are never public: they become an unlisted run. What remains possible is using the free
runner's time for other purposes; the per-person limit and the job timeout bound it.

**Maintainer approval.** Everything else (`colab-highmem`, which spends the maintainer's Colab units, and
publishing) waits until a maintainer adds the label `benchmark: approved`, and `benchmark: publish` to publish to
the results site. Maintainer-approved runs are trusted: they may push source builds to the image cache and save
caches. Editing the issue afterwards removes the approval.

Issues opened through the GitHub API by people without write access lose their labels; the MCP server therefore
writes the marker `<!-- ldbench:benchmark -->` (or `<!-- ldbench:jmh -->`) into the body, and the bot adds the
label.

## 3. Results come back to the issue

The bot comments when the run starts (with a link to the workflow) and when it finishes:
the summary table, significant per-query changes, failures, and a link to the full report on
the results site, for example `https://<owner>.github.io/ldbench/runs/<run_id>/index.html`,
and closes the issue. A failed run leaves the issue open (label `benchmark: failed`). Edit the issue
to fix the request: on the free GitHub runner profiles that starts it again, on others a maintainer
approves it again.

Building a branch or PR from source takes a long time on a free runner. Each commit is built
only once: the image is cached in the repository's container registry and every later run of
the same commit pulls it. If you publish an image of your branch and use `image:...`, nothing
is built.

Maintainers can also start runs directly: **Actions → benchmark → Run workflow** (same fields).

## Reading the report

- **Verdict**: the geometric mean of per-query wall-time ratios, with counts of significant
  improvements and regressions, and whether every query succeeded and matched the official
  TPC answers.
- **Totals**: any metric summed over the queries that succeeded everywhere (wall, CPU,
  scheduled, planning, input bytes and rows, peak memory, spill, exchange data, ...), as a
  chart and a table with the change against the baseline.
- **Per query**: pick a metric and a configuration; the chart shows the % change per query
  with its 95% interval (green and red are significant) or the absolute values. The table
  below sorts by any column and filters by query, significance and problems.
- **Query details** (click a query): every metric side by side, every measured run, the two
  query plans with changed lines highlighted, and the SQL.
- **Settings that differ**: what the effective configuration changed between configurations.

On shared GitHub runners, trust CPU time, input bytes and plan changes more than small wall-time
differences.

### External CPU time (`engine_cpu_ms`) vs engine-reported CPU (`total_cpu_ms`)

Engines report their own CPU counters differently:

- **`total_cpu_ms`** is the engine's own query statistic (Trino's `totalCpuTime`). It measures driver/operator time
  inside the query engine and leaves out JVM compilation (JIT), garbage collection, background threads and sidecars.
  DuckDB and DataFusion do not report a comparable `total_cpu_ms`.
- **`engine_cpu_ms`** is measured from outside the engine using Linux cgroup v2 `cpu.stat` (`usage_usec`) across
  every container, process, pod or server the engine uses (coordinator, workers, and sidecars such as OPA or a TLS
  proxy in the same pod). It is kept beside `total_cpu_ms` and never mixed with it.

How `engine_cpu_ms` is measured:

- **Before and after only.** Counters are read immediately before and after each query (in `compare` / `run`) or each
  user level (in `load`), with nothing read in between so measuring does not disturb the query. In load tests,
  `engine_cpu_ms_total` covers the full level window (including ramp and drain) and `engine_cpu_ms_per_query` divides
  by all finished queries in that same window.
- **Idle CPU cost.** Background work of an idle engine (heartbeats, JIT/GC idle work) is measured once after startup
  and shown beside `engine_cpu_ms` (`idle: X ms/s (not subtracted)`).
- **Fail-closed.** Both reads check the process identity (`boot_id`, `pid`, `start_time`, `cgroup`), kernel limits
  (`cpu.max`, `memory.max`), and `memory.events` (`oom_kill`). If any server is unreachable, an engine restarts, a
  limit changes, an OOM kill occurs, or a file is missing/malformed, the measurement is recorded as invalid with a
  reason — never `0`.
- **Cluster types.** Supported on `docker` (container cgroups), `process` (dedicated `systemd-run --user --scope`
  cgroups; if an engine shares a cgroup with `ldbench`, it is reported as `not measured`), `kubernetes` (via
  `kubectl exec` into the engine pods), and `command` clusters (built into `_service.py` for remote DuckDB/DataFusion,
  and via the standard-library read-only `_cpumeter.py` service rendered into `$LDBENCH_CONFIG_DIR/cpu-meter` for
  Trino or other server engines whose deploy script writes `$LDBENCH_CONFIG_DIR/cpu-meters`). `external` clusters and
  older results without `engine_cpu_ms` show `not measured`. The AWS example scripts were not tested on AWS.
- Set `LDBENCH_CPU_METER=0` to disable external CPU measurement.

### Where the time of a run goes

The log and `summary.md` say in how much of the time queries ran, the run page shows it per configuration, and
`time_use` in `result.json` has the numbers, all in seconds:

```json
"time_use": {
  "seconds": 125.0,
  "parts": {"prepare": 4.0, "configurations": 110.5, "teardown": 9.0, "other": 1.5},
  "configurations": [
    {"id": "trino/default", "round": 0, "seconds": 110.5,
     "parts": {"start": 14.0, "plans": 6.0, "warmup": 30.0, "measured": 55.0, "statistics": 4.0, "stop": 1.0, "other": 0.5}}
  ],
  "deployments": [{"configurations": ["trino/default"], "seconds": 119.5}],
  "up_seconds": 119.5,
  "busy_share": 0.7113
}
```

| part of the run | |
|---|---|
| `prepare` | before the first configuration: image pulls, builds, datasets |
| `configurations` | the sum of the configurations below |
| `extra_passes` | profile mode and counting storage requests, after the measurement |
| `teardown` | removing servers that your scripts started, outside a configuration |

| part of a configuration in one round | |
|---|---|
| `start` | deploy or restart, until the engine is ready |
| `plans` | one `EXPLAIN` per query |
| `warmup`, `measured` | running queries, also failed ones. In a load test the whole phase, however many users it has |
| `ramp`, `drain` | load tests and replays: before the measured time, and after it until the last query has ended |
| `statistics` | what the engine's client did after the last row: fetch the statistics, hand over the rows |
| `results` | checking the answers and comparing them between engines |
| `stop` | stopping the engine, and the teardown when the servers do not stay |

- The parts add up to `seconds`. `other` is the rest, and a part that did not happen is missing. In load
  tests, statistics are fetched while other users run queries, so they are inside the phases.
- `deployments` (only with [servers that your scripts start](#servers-that-your-own-scripts-start)): from the
  start of the deploy to the end of the teardown, about what you pay for. A teardown that failed counts until
  its last try.
- `up_seconds` is the time in which a configuration was running, from its start to its stop, or a deployment
  existed. Time in which both were true counts once, and extra passes do not count.
- `busy_share` is the time of `warmup`, `ramp`, `measured` and `drain` divided by `up_seconds`.
- `duration_seconds` begins later than `seconds`: without the pulls and datasets that `ldbench` prepares
  first.
- Results of older versions have no `time_use`.

Plans are captured in every run, because a changed plan is often the reason for a changed time. By default,
`EXPLAIN` runs **after** the last timed execution of each query (`plans_timing: after`), so nothing is sent to the
engine for a query before its first execution (apart from opening the session). Set `plans_timing: before` (or
`--plans-timing before` on `compare`) to capture plans before the first execution, or `--no-plans`
(`capture_plans: false`) to skip them. The report states when plans were taken.

### Fairer comparisons

- **Opposite round order (`reverse_rounds: true` / `--reverse-rounds`).** In runs with `rounds: 2` or more
  (both `compare`/`run` and `load`), every second round runs configurations in reverse order (`A, B` then `B, A`),
  spreading host and cache state evenly. Every round's execution order and per-round totals appear in `result.json`,
  `summary.md` and the HTML report.
- **Warning when limits or conditions differ.** Whenever configurations in a comparison table ran with different
  effective memory limits (for example one with a hard limit and another with none), CPU limits, server counts,
  table data/layouts, or (for load tests) load settings, a warning banner appears above the table listing each
  configuration's actual values.
- **Sources for engine settings (`setting_sources`).** Any target, variant or run config may attach an optional
  `url` (or `link`) and `date` to engine settings — either in a `setting_sources:` mapping or inline as
  `{value: ..., source: {url: ..., date: ...}}`. The report lists each configured setting with its source, and marks
  settings without one as `source not given`.
- **Harness commit.** Wheels and source distributions embed the `ldbench` commit at build time (`hatch_build.py`).
  At run time, `git` is only queried when running directly from an `ldbench` checkout; an installed copy without
  git metadata or inside another repository never records the surrounding repository's commit (it uses its built-in
  commit or `"unknown"`).

## A regression gate

`ldbench gate` turns a finished benchmark run into an exit code, for CI:

```bash
uv run ldbench compare 484 github:me/trino@my-branch -b tpch --rounds 2 -n 5
uv run ldbench gate results/<run_id> --confirm --markdown comment.md --json gate.json
```

**In CI on shared runners** use `--rounds 2 -n 5`, and `gate --confirm` in the same job, because the re-run needs the
same machine. Without `--confirm`, 7% of the runs of an unchanged build fail this way. `--confirm` can only lower that
(it cut 16% to 1% for runs of one round), but takes extra time when something looks slower, and misses more small
slowdowns (numbers below). The defaults of `compare`, 1 round of 3 runs, are too noisy for a gate: 23% of unchanged
runs fail, and 44% of those with 90 or more queries. Without `--confirm` nothing is run.

| exit code | meaning |
|---|---|
| 0 | pass: no check failed |
| 1 | regression; it wins when other queries cannot be judged |
| 2 | can't tell: something could not be compared, or the command could not do its job |

Every other target is compared with the baseline (`--baseline NAME`, default: the first target) in the same variant
and layout. To compare the variants of one target, give a configuration id such as `t0-484/default`. The baseline and
the change must come from the same run; `ldbench report` shows runs of different days side by side. Load and replay
runs are refused.

A query fails a check when its median grew by more than the limit **and** by at least the minimum change **and** the
95% interval excludes "no change":

| check | limit | minimum change | metric in `result.json` |
|---|---|---|---|
| wall time | `--max-slowdown 20%` | `--min-slowdown 100ms` | `wall_ms` |
| CPU time | `--max-cpu-increase 20%` | `--min-cpu-increase 100ms` | `total_cpu_ms` |
| engine CPU time | `--max-engine-cpu-increase 20%` | `--min-engine-cpu-increase 100ms` | `engine_cpu_ms` (external cgroup v2 CPU across all engine servers/sidecars) |
| storage requests | `--max-requests-increase 10%` | `--min-requests-increase 10` | `storage_requests`: not reported yet, so not checked (profile mode and `--storage-requests` count requests, but only once per query, which cannot tell a change from chance) |
| bytes read | `--max-bytes-increase 5%` | `--min-bytes-increase 1MB` | `physical_input_bytes`, from storage or a file system cache |

- **Always a regression:** a wrong result, a query that fails only on the change, a changed engine that does not start
  and, without an official answer, another number of rows or other values than the baseline. A wrong result fails also
  when the baseline's is wrong, so a build that gets one query wrong always fails.
- Values are compared in any order when both results were stored (up to 1,000 rows), unless the query has a `LIMIT`
  that may have cut the result; a single one at the end that was not reached did not. Whole numbers must be equal,
  columns with fractions may differ by 0.01 or 1e-6 of their value. From 2^53 on, numbers that the result keeps as
  floats are not exact and may differ by 1e-9 of their value.
- **Can't tell:** fewer than 3 measured runs on a side, missing runs (an interrupted run), a query or a metric that
  only one side or some of the runs have, values that are not numbers, a baseline that did not start, and a run where
  more than half of the planned queries could not be judged.
- **Listed, without changing the exit code:** queries that fail on both sides or only on the baseline (the first line
  of the output counts what was not compared), increases over the limit that are within the noise or below the minimum
  change, and queries that return as many rows as the baseline but other ones, when a `LIMIT` may have cut them (ties
  can do that on the same build) or the rows were not stored. Check these yourself. With a minimum of 100 ms, a query
  of 50 ms can get twice as slow and still pass.
- A metric that the run does not report is named as not checked. If you set a limit for it, the gate can't tell.
- Two different engines are compared by the metrics that both report. DuckDB has no CPU time and bytes read as Trino
  defines them, and DataFusion no CPU time, so these are listed as not compared, and the wall time and the results
  decide.

**How often does it fail an unchanged build?** The defaults come from published runs on the free GitHub runners. No run
measures the same build twice, so the rounds of one configuration, each on a fresh cluster, were compared with each
other in both directions (53 configurations with 4 rounds, from 21 runs; median 22 queries). Share of comparisons that
would have failed:

| limit for wall and CPU time (minimum 100 ms) | 1 round of 3 runs | 1 round of 5 | 2 rounds of 5 | 1 round of 5, and the same check again in a re-run |
|---|---|---|---|---|
| 10% | 45% | 41% | 27% | 7% |
| **20% (default)** | 23% | 16% | 7% | 1% |
| 25% | 15% | 8% | 2% | 0% |

The last column compares two of the four rounds and takes the other two as the re-run; another 1% ended as "can't tell"
at the default limits. For 2 rounds of 5 no rounds were left, so that was not measured with `--confirm`.

The more queries, the more false alarms. The same 53 configurations at the default limits, by number of queries:

| queries (configurations) | 1 round of 3 runs | 1 round of 5 | 2 rounds of 5 |
|---|---|---|---|
| fewer than 40 (38) | 20% | 14% | 7% |
| 40 to 89 (7) | 18% | 11% | 7% |
| 90 or more (8) | 44% | 28% | 6% |

With 2 rounds of 5, a 30% slowdown of a query of 0.5 s or longer was found in 98% of the cases, a 20% one in 60%. On a
quiet machine of your own you can lower the limits. Use at least two rounds: they alternate the targets. Bytes read
almost never vary by 5%: 1 false alarm in 7,556 query comparisons of 3 runs, none with 5.

`--confirm` runs the queries that got slower (or read more) again, with the run config recorded in `result.json` and
all its targets, and fails only on what is over the same limit again. If the increase is there again but within the
noise, the result is "can't tell". Other findings of the re-run are listed; a wrong result or a new error in it fails
too. The re-run is kept in `<run>/confirm/`. Wrong results and errors of the first run are not re-run: they fail at
once.

Fewer false alarms cost detection, because a slowdown has to show twice. The same configurations, queries of 0.5 s or
longer, 1 round of 5:

| slowdown | found without `--confirm` | found with it | can't tell |
|---|---|---|---|
| 20% (at the limit) | 58% | 33% | 4% |
| 30% | 95% | 91% | 1% |
| 50% | over 99% | over 99% | under 1% |

A re-run needs the same kind of machine, the datasets already built there, a cluster that ldbench starts itself, and
targets that still are the builds that were measured (a branch may have moved). Otherwise the result is "can't tell".
The run config in the file is not trusted: targets must have the forms that requests accept (a release, `image:`,
`github:owner/repo@ref`, a pull request; no `git:` or `tarball:`), a branch is looked up before anything is built, and
settings that `--confirm` does not know refuse the re-run. In the process runtime, where Trino runs without a
container, so do `jvm`, `config` and `catalog` settings, unless they are one of the variants in `profiles/variants/`.
DuckDB and DataFusion are re-run only at an exact release (not `latest`), with the settings they accept, and only with
the files that were measured: `result.json` has the hash of every package and extension, and ldbench compares them
before any of these files runs, also after a new download. A result without these hashes is "can't tell". Engines from
plugins are not re-run, because a file must not choose which code runs here.
The re-run still starts the images and builds named in the file, as `ldbench compare` would, so use it where you ran
the benchmark, not on a file from someone else.

## Profiling a change (profile mode)

Set **profile_mode** (workflow form, **Profile mode** in the issue form, `profile_mode: true` in a
request or run config, or `profile_mode: true` in the MCP tool `open_benchmark_issue`) to see
where the time goes. After all timed runs, so the timings are unaffected, every configuration
gets a fresh cluster with an extra `jmx` catalog and runs each query three more times: a warmup
pass, a pass under async-profiler in CPU mode and a pass under async-profiler in allocation
mode. The CPU pass records per query:

- the operator summary from Trino's query info, summed by operator type (CPU, wall, blocked,
  input and output rows and bytes, peak memory), top 10 by CPU;
- GC count and time, allocated bytes and S3 request counts (GET, HEAD, LIST, ...), as JMX
  deltas summed over all nodes.

Results: `results/<run>/profile.md` (also in the job summary) with per query the top operators
and their CPU share, the 30 hottest Java frames (self time) per configuration and the frames
that changed most against the baseline; `results/<run>/profiles/<configuration>/` with
`cpu.collapsed` / `alloc.collapsed` (stacks merged over nodes, values in CPU ns or bytes) and
flame graphs (`cpu.html`, `alloc.html`, one per node); and a `profile` section in
`result.json`. Download them from the workflow's `results` artifact. For a published or unlisted
run, the MCP tool `get_run_profiling` (`run_id` or `share_token`) returns the top operators, JMX
deltas and flame graph links. A profiling failure is listed in `profile.md` and never fails the run.
An engine without a CPU profile (DuckDB, DataFusion) has none of this, and `profile.md` says so.

At the end every query runs once more, after its usual warmups, and leaves a
[query profile](query-profile.md): phases, stages, operators, workers, cache and storage in one format for every
engine, in `results/<run>/profiles/<configuration>/queries/<query>.json.gz`. On the site, open a query of the run and
follow **Query profile**: one configuration, or two side by side. The MCP tool `get_query_profile` returns the same in short.

## Storage requests and simulated latency

The local storage answers in about a millisecond, a cloud object store in tens of milliseconds. So a change that
doubles the number of small reads looks free locally. An optional proxy between the engine and S3 shows it,
in two independent ways. Both are off by default, and then no request passes through a proxy.

They are options of `ldbench compare`, `ldbench sweep` and run configs, not of hosted requests. Load tests and replays
refuse both (they need one query at a time). All three built-in engines (`trino`, `duckdb`, `datafusion`) support the
storage proxy:

- `--storage-requests` (`storage_requests: true`) works with the local stack (`docker` / `process`), with an external
  S3 / AWS S3 stack (`LDBENCH_STACK=external`), and with `cluster.type: command`. Existing clusters
  (`cluster.type: external`) and `cluster.type: kubernetes` are refused.
- `--storage-delay` (`storage_delay: <name>`) stays local-only: it requires the local storage and a `docker` or
  `process` cluster on this machine.

In the Docker runtime ldbench reads HAProxy's counters through a socket in a mounted folder; Docker Desktop for macOS
may not support that (not tested).

### Count the requests of every query

```bash
ldbench compare 483 484 -b tpch --storage-requests       # run config: storage_requests: true
```

The timed runs do not change. After them every configuration gets one more, untimed pass on a fresh cluster behind the
proxy, one query at a time. `summary.md` lists the requests per query and `result.json` has them in
`storage_requests.configurations.<configuration>.queries.<query>`:

- `storage`: an execution after the run's warmups, like the measured ones. Trino keeps small files in memory by default,
  so this can be an empty list: it was measured and nothing was read from storage. To see every read, compare with a
  variant that sets `iceberg.metadata-cache.enabled: "false"` for the `iceberg` catalog (checked with Trino 484).
- `statements`: the same for each statement, in their order, when the query has several (TPC-DS q14, q23, q24 and q39).
- `first_execution`: the first execution of the query on that cluster. Its caches hold what the queries before it left.
  It is missing without warmups, and when Trino was still starting and the execution had to be repeated.

Both have one entry per operation and purpose: `{"op": "GET", "purpose": "footer", "count": 40, "bytes": 2621440,
"ms": {"p50": 1.8, "p95": 4.1}, "retries": null, "throttled": 0}`. `ms` runs from the arrival of the request to the
last byte of the response, so it includes the time the engine took to read it. `bytes` are body bytes. `retries` is
always `null`: a proxy sees that a request comes again, not why.

| purpose | how it is recognized |
|---|---|
| `table_metadata`, `manifest` | `*.metadata.json` and `*.avro` in a table's `metadata` folder; manifest lists count as manifests. With the REST catalog Trino gets the table metadata from the catalog, which reads it past the proxy |
| `footer` | a Parquet or ORC read that includes the end of the file or lies in the footer. Engines read a fixed size there, which can include indexes or data |
| `index` | a Parquet read between the column data and the footer, or between row groups: page indexes and bloom filters |
| `data` | every other read of a data file, also a small file read in one request with its footer, and `HEAD` on a data file |
| `delete_file` | position deletes (by their columns), files that name their delete type, `*-deletes.*`, deletion vectors (`.puffin`). An equality delete file without such a mark counts as `data`, and so does every ORC delete file not named like that, because only Parquet files are looked into |
| `write` | `PUT`, `POST` and `DELETE` |
| `other` | `LIST`, statistics files and everything else |

The byte ranges are compared with the real layout of each Parquet file, which ldbench reads directly from the storage
after the pass. If that fails (`unreadable_footers`), only reads of the end of the file are told apart and the rest is
`data`.

#### Counting on real S3 (`LDBENCH_STACK=external`) and `cluster.type: command`

When the stack is external or the cluster type is `command`, ldbench starts its own pure-stdlib re-signing counting
proxy (`src/ldbench/s3proxy.py`) instead of HAProxy. The timed runs still talk directly to S3 and never go through the
proxy; only the untimed counting pass points engines at the proxy, using plain HTTP, path-style addressing, and dummy
keys that are discarded as soon as the counting pass ends.

**Why re-signing instead of host-header passthrough:** Trino, DuckDB, and DataFusion each ship a different S3 client.
With host-header passthrough, every engine would have to sign for the real S3 hostname while connecting to the proxy's
IP over TLS (requiring custom DNS/SNI tricks or TLS MITM). Re-signing works uniformly across all three engines without
TLS MITM, keeps real AWS credentials off the counting-pass engine config, and lets the proxy enforce a strict
read-only single-bucket/single-prefix policy before forwarding over TLS to S3.

**Configuration:**

- `storage_requests: {warmup: 1}` in a run config sets a smaller warmup count for the counting pass alone (by default
  it repeats the run's own `warmup`, which can take longer than the timed part when `warmup` is 15 or 20).
- `LDBENCH_STORAGE_PROXY_BIND`: private-network `IP[:port]` the proxy listens on for engines (required for
  `cluster.type: command`, e.g. `<private-ip>:18334`; on this machine defaults to `127.0.0.1:0`, or the `ldbench` Docker
  bridge gateway for containerized Trino). Wildcard (`0.0.0.0`, `::`) and public IPs are refused unless
  `LDBENCH_STORAGE_PROXY_ALLOW_WILDCARD=1` is explicitly set (for example inside a container on a private network).
- `LDBENCH_STORAGE_PROXY_ENDPOINT`: optional URL advertised to engines if they reach the proxy under another private
  address than `LDBENCH_STORAGE_PROXY_BIND`.
- `LDBENCH_STORAGE_PROXY_PREFIX`: optional prefix inside `LDBENCH_WAREHOUSE_BUCKET` to restrict reads to.

**Security and failure model:**

- **Private network + configured storage only:** the data port binds only to a private/loopback address and forwards
  only to the configured S3 endpoint (or AWS S3 in `LDBENCH_S3_REGION` over TLS).
- **Read-only, one bucket, one prefix:** only `GET` and `HEAD` are allowed; writes (`PUT`, `POST`, `DELETE`) and
  requests outside the configured bucket or prefix are refused (`403`). When restricted to a prefix (e.g. `ns/`),
  `HEAD /<bucket>/ns` (without trailing slash) is knowingly allowed because some S3 clients probe the folder path
  itself, while `GET /<bucket>/ns` and bucket listings outside that prefix are refused.
- **Strict path and body checks:** paths are decoded once, validated, and re-encoded per AWS SigV4 rules. `.` and `..`
  (including double-encoded `%252e%252e`), control characters, backslashes, double leading slashes, repeated query
  parameters, auth query parameters, and requests with a body (`Content-Length > 0` or `Transfer-Encoding`) are
  refused. Every refusal closes the TCP connection immediately so an unread body cannot smuggle a second request.
- **Credentials:** the proxy uses `LDBENCH_S3_ACCESS_KEY`/`LDBENCH_S3_SECRET_KEY` (and optional
  `LDBENCH_S3_SESSION_TOKEN`) when set, or resolves the AWS credential chain (environment, shared credentials file,
  container metadata, EC2 IMDSv2) and renews temporary keys 5 minutes before expiry. Keys, tokens, signatures, and
  raw exception text are never logged.
- **Loopback control port & fail-closed counts:** counts, idle wait, and drain run on a second port bound strictly to
  `127.0.0.1`. A per-process identity token detects restarts. Any refused request, proxy restart, upstream/credential
  error, counter mismatch, or query with 0 counted reads fails that query's count (never returning a lower count) while
  the rest of the run continues.

**What was tested vs not tested on AWS:** all unit tests (official AWS SigV4 test vectors, strict refusal checks,
credential renewal, failure modes, signature-verifying stand-in store, and timed-run isolation) and live 3-engine
TPC-H SF1 counting runs (Trino, DuckDB, DataFusion against a stand-in external stack) were run locally. Live runs
against real AWS S3 and EC2 IAM roles have not been executed on AWS yet.

**Plugin engines and `storage_proxy`:** an engine plugin that supports `--storage-requests` or `--storage-delay`
must include `"storage_proxy"` in its `capabilities` and, in `start()`, read its S3 endpoint and credentials from
`stack.engine_s3_config(host=...)` (or `stack.engine_s3_endpoint()`) so all S3 reads pass through the proxy when
one is active.

### Simulate a slower object store

```bash
ldbench compare 483 484 -b tpch --storage-delay s3-standard    # run config: storage_delay: s3-standard
```

The whole run, timed executions included, goes through the proxy, which delays the first byte of every response and
limits the bandwidth of every request. The numbers come from a reviewed file in `src/ldbench/profiles/storage/`.
`s3-standard` has a median of 32 ms and 50 MiB/s per request, from
[published measurements of S3](https://vldb.org/pvldb/vol16/p2769-durner.pdf). ldbench did not measure them; the file
says how they were read. The model is too fast for medium reads: for 1 to 4 MiB it gives about half of the total time
that the paper measured, and a third to a quarter of the time to the first byte. Equal requests get equal delays in every configuration of a
round (fixed seed, plus the round number).

Such a run is marked as simulated in `result.json` (`settings.storage`), the report (also a merged one), the output of
`ldbench gate` and the site,
and it counts as a different machine, so its timings never join a history of undelayed runs. The site's list of single
query changes (Explore) leaves it out. Data that Trino has
in its cache is not delayed, as in production. The delay does not include throttling, connection setup or TLS.

### What the proxy costs

The proxy is HAProxy. It only forwards to the local storage, changes no signed header and keeps no file. Measured twice
on a busy, shared 4-core machine where client, proxy and storage used the same cores, so read these as orders of
magnitude:

| ranged GET | storage directly | counting | delay profile with zero delay | proxy limit: counting / delay |
|---|---|---|---|---|
| 16 KiB, 1 connection, median | 0.95-0.99 ms | 1.08-1.12 ms | 1.2-1.6 ms | |
| 16 KiB, 64 connections, requests/s | 1,800-3,600 | 2,000-3,700 | 1,600-2,500 | 11,600-18,700 / 9,200-16,300 |
| 8 MiB, 16 connections, GB/s | 2.0-3.4 | 1.6-2.3 | 1.1-1.3 | 1.9-3.0 / 1.4-2.1 |

The last column is the proxy in front of a test server that answers at once. For small requests the storage is the limit,
not the proxy. For large parallel reads the proxy can be: on such a machine a simulated run stops being faithful at about
1.1 GB/s, which is about 20 requests at 50 MiB/s at the same time. The proxy also uses CPU of the machine that runs the
engine. Counting is not affected, because its pass is untimed.

## Benchmarking access control (OPA)

Use the `logistics` benchmark (or any other one) with **Access control** `opa` or `opa-batched`, or with the
settings variants `access-control`, which run every target three times in one run: without access control, with
OPA (one request per check) and with batched OPA. ldbench starts an OPA server next to Trino with the
benchmark's policy; the policy answers immediately, so the run measures what Trino does with the answers. Each query also records how many policy queries it sent
to OPA (`opa_requests`, read from OPA's `/metrics` before and after the execution; a metric in the report and a
table in `summary.md`), which shows whether a change saves round trips even when wall time does not move.

| logistics queries | what they measure | access control |
|---|---|---|
| `i01`-`i06` | metadata discovery (`information_schema`, `SHOW`) over 1,033 tables and 22,000 columns | with and without |
| `w01`-`w03` | the 1,000-column table and a query over 140 empty tables | with and without |
| `j01`, `j05`, `j15`, `j30`, `m05` | 1 to 30 operational tables, as the harness user (no filters) | with and without |
| `j*_simple` | row filter on a column of the table (`status = 'ACTIVE'`) | needed |
| `j*_exists`, `j*_in` | row filter with an `EXISTS` / `IN` sub-query on `access_manifest`, on every table | needed |
| `j05_*_narrow`, `j05_*_wide` | the same at 0.3% and 78% selectivity (17% otherwise) | needed |
| `j*_grants` | row filter on `access_grants`, a table of (user, container) rows, for the rows of the current user | needed |
| `j05_mask`, `m05_mask`, `*_mask_exists`, `*_mask_grants` | column masks (NULL, SHA-256, redaction), alone and with a row filter | needed |

`bench_exists`, `bench_in` and `bench_grants` see exactly the same rows, so `j05_exists`, `j05_in` and `j05_grants`
return the same answer: they compare three ways to write one rule.

### Comparing engines

The profile `rules` runs every engine with the same rules: Trino with `opa-batched`, any other engine with its own
access control, configured from `benchmarks/logistics/rules.yaml`. The engine needs the capability `access_control`
(a plugin; DuckDB and DataFusion have none). It can say which kinds of rules it enforces (`access_rules` in
`engines/base.py`); a query that needs another kind is then listed as not supported, with the kind. The subset `portable` leaves out the queries whose filters look the same
for every user (`EXISTS` / `IN` on `access_manifest`), which not every engine can express:

```yaml
benchmark: logistics
scale_factor: 1
queries: portable
targets:
  - {name: trino, source: "484"}
  - {name: mine, source: latest, engine: myengine}
variants:
  - {name: open, access_control: none}
  - {name: rules, access_control: rules}
```

Read two numbers per engine: the time with rules, and what the rules add to its own time without them (compare `j05`
with `j05_grants` in both variants; `j05` as the harness user shows what the checks alone cost). A filtered query
reads fewer rows, so it can be faster than the same query without a filter. For a fair ratio look at
`j05_grants_wide`, which keeps 78% of the containers.

Compare the same query between configurations (planning time, CPU, peak memory) and in the query details the
joins of the plan (e.g. how many `SemiJoin` and whether `REPLICATED` or `PARTITIONED`). Things found while
building it: without batching, `information_schema.columns` over about 1,000 tables fails with Trino's default
OPA HTTP client settings ("Max requests queued per destination 1024 exceeded"); and an `EXISTS` row filter that
names the attribute table's key like the filtered column (`m.container_id = container_id`) compares the attribute
table with itself and filters nothing, so `access_manifest` calls its key `manifest_container_id`.

## Comparing a JMH micro-benchmark

For a change to a function, an operator or a reader, Trino's own JMH benchmarks are often more precise than
whole queries. **Actions → jmh** (or `ldbench jmh` locally) takes a baseline and a change (release,
`github:...@ref`, `pr:N`, `pr-base:N`), the Maven module and a JMH include regex, for example module
`trino-main` and `BenchmarkBlockSerDe.deserialize`, plus optional parameters (`type=BIGINT,VARCHAR`). Both
builds run on the same runner, alternately, and the summary shows every benchmark and parameter combination with
the change and its 95% interval. The baseline runs the change's benchmark classes (copied for the build), because
pull requests often add the benchmark they report; choose `own` to run each build's own benchmark code. The first build of a commit takes a while; later runs reuse it.

Anyone can request a JMH comparison with the [JMH issue form](https://github.com/LakeDive/bench/issues/new?template=jmh.yml)
or the MCP tool `open_jmh_issue`. It always runs on the free GitHub runner, so it starts automatically (same
per-person limit as benchmark requests), with a read-only token and no secrets; the bot posts the summary table to
the issue (`get_my_benchmark_request` returns it) and the raw `result.json` / `jmh.json` are in the workflow's
`jmh-results` artifact. JMH results are not published to the results site.

## Load tests and workload replay

A normal run sends one query at a time. To see whether a cluster takes a given load (queuing, resource group
limits, memory, GC, spill), request a **load test** (benchmark queries with concurrent users) or a **replay** (a
window of a cluster's own queries from its audit table). They are requests like every benchmark: the same issue
form (or the site's request page, or the MCP tool `open_benchmark_issue`), the same validation and start rules, the
same jobs, publishing (listed or unlisted with a share link) and the same site, on bench.lakedive.org and on an
on-prem deployment alike. What a deployment can run is set by its reviewed cluster profiles: a profile allows load
tests with a `load:` section and replays with a `replay:` section that lists the audit tables of its cluster.

### Load test with benchmark queries

From an issue or the request page: pick a **Load test** (`quick`: 1 and 4 users, 1 minute per level; `standard`:
1, 2, 4 and 8 users, 3 minutes; `capacity`: up to 16 users on profiles that allow it). Combine it with the settings
variants `resource-groups` (no resource groups vs. one group running at most 2 queries) to see what a limit does.
From your machine, the same run:

```bash
uv run ldbench load 484 -b tpcds --sf 1 -q quick --users 1,4,8 --duration 3m --ramp 15s \
    --mix 'tag:point-lookup=80,q03+q07=20' --label baseline --notes "default settings"
uv run ldbench load 484 -b tpch --users 4 --variants src/ldbench/profiles/variants/resource-groups.yaml
```

Every configuration (target x variant) gets a fresh cluster, one warmup pass of every query, then the user levels
in increasing order. Each user runs its own seeded sequence of queries; without `--mix` a shuffled order of every
selected query. A mix selector is a tag, a named subset or query ids joined with `+`; one that matches none of the
selected queries is an error. Queries made of several statements with DDL (a `CREATE VIEW` first) are left out,
because concurrent users would create the same view. The report lists every query left out with the reason
(`load.left_out` in `result.json`). Requests are rejected when the load test would not fit in a
job (about 300 minutes for targets x variants x layouts x rounds); the request comment shows the estimate.

- **Refused and failed statements beside latency.** Both `summary.md` and the web load page show refused and failed
  statement counts and shares beside latency percentiles. When the refused/failed share exceeds
  `--max-failure-share` (`load.max_failure_share`, default `0.05` = 5%), the level's latency is marked **not
  comparable** so an engine that refuses most statements cannot look fast.
- **Stop early (off by default).** Pass `--stop-early` (`load.stop_early: true`) to end a user level and skip higher
  user levels once at least `stop_early_min_executions` (default 20) statements finish and their refused/failed share
  reaches `--stop-early-share` (default `0.9`). Both `result.json` and the report record why it stopped early and
  which higher user levels were skipped.
- **Distinct user names.** By default all virtual users share one login (`--distinct-users one`). Pass
  `--distinct-users per-user` (one user name per virtual user: `ldbench_u1`, `ldbench_u2`, ...) or `--distinct-users N`
  (a fixed pool of `N` user names assigned round-robin) to test engines with per-user concurrency or resource-group
  limits. Trino opens each session with that user name; library engines without user accounts (DuckDB, DataFusion)
  open an isolated session per virtual user. The chosen mode is recorded in `load.distinct_users` and shown in the
  report.
- **Cache status and partial totals.** The web load page shows `"no cache"` only when ldbench actually inspected the
  engine's cache state; engines whose caches cannot be read show `"not reported"`. When a per-execution total (such as
  CPU time or data read) covers only part of the executions in a level or SQL group, the report shows how many
  executions it covers (`covered/total`).
- **Table state and Iceberg snapshots.** Load tests record the same `datasets` summary (including each table's Iceberg
  `snapshot_id`) as normal runs, including on external stacks. The web load page shows it in the **Datasets and Iceberg
  layout** panel (or `"not reported"` for older results), and comparing two load tests with different table states
  displays a warning naming the differing snapshots.

On a profile of an existing cluster (`cluster.type: external`, e.g. on-prem) the target is `external` (the version
the cluster runs) and the benchmark tables live in `cluster.catalog`.`cluster.schema` there (loaded once if
missing). An existing cluster keeps its own settings: only session properties apply, and settings the benchmark
needs (e.g. hierarchy's `query.max-stage-count`) are listed in the report as not applied. Profiles and run configs
never hold a password or token, only `password_env`, `token_env` or `token_file` ([token login](profiles.md#token-login));
the workflow gives the trusted job the repository secrets `TRINO_PASSWORD` and `TRINO_TOKEN` (never an auto-approved
one).

### Load tests of other engines

A load test needs an engine that runs several sessions at the same time (the capability `concurrent_sessions`;
`ldbench engines list` shows it). Trino, DuckDB and DataFusion have it and a
[plugin](../README.md#adding-an-engine-or-connector) can have it. ldbench refuses the load test of an engine without
it before anything starts.

```bash
uv run ldbench load latest -b tpch --users 1,4 --engine duckdb
```

For several engines in one load test write a run config with `engine:` on the targets and a `load:` section:

```yaml
# uv run ldbench run load.yaml
benchmark: tpch
targets:
  - {name: trino, source: "484"}
  - {name: duckdb, engine: duckdb, source: "2.0.1"}
load: {users: [1, 4], duration: 1m, ramp: 10s}
```

- **The same work.** All configurations run the queries that every one of them can run. The others are left out for
  all, and the report says which configuration could not run them and why. A `--mix` selector that has no query left is
  an error. A run of Trino alone is not changed by this. Runs have the same `workload_id` when they did the same work,
  also on different engines.
- **Wall time** is measured by the client until the last row is read, including any wait inside the harness. For an
  engine that runs on the harness's machine without a server there is no network in it; the report says so. DuckDB and
  DataFusion [on a server of their own](#duckdb-and-datafusion-on-a-server-of-their-own) have it in their times.
- **Between queries** is what a user waits from the end of one query to the start of the next, without the think time
  (median). A Trino user fetches the statistics of the query in that time, about 30 to 100 ms. Another engine may need
  almost nothing, and then has more queries per second at the same wall times. So compare wall times too.
- **Restarts.** When a query ends the engine's process, all queries that ran at that moment count as
  `engine_restarted`, also the one that caused it when another one ran at the same time. The level is marked as
  disturbed and is not compared with other runs. Before the next level the warmup runs again; if it fails for a query
  that worked before, the next level is disturbed too.
- **Queries that do not stop.** A query that still runs one minute after it was cancelled counts as `cancelled`. Its
  level, and every level that it still runs into, is marked as disturbed.
- **Numbers an engine does not report** (CPU time, data read, time in queue) are left out, not 0. Without CPU time the
  SQL groups are sorted by wall time. Without telemetry only the harness's own CPU and its queries in flight are
  sampled.

### Replay of a window of a cluster's queries

A cluster profile that can replay (copy `profiles/clusters/external-example.yaml` into your profiles overlay,
`LDBENCH_PROFILES_DIR`):

```yaml
cluster: {type: external, url: "https://trino.internal:8443", catalog: iceberg, user: svc_replay,
          password_env: TRINO_PASSWORD}
replay:
  tables: [lake.audit.trino_events]   # the audit tables requests may read (reviewed, as every other choice)
  format: lakedive-events             # column mapping; or `columns:` for another layout
  identity: [impersonate, single-user]
  timeout: 30m                        # per replayed query
  drain_timeout: 10m
  store_sql: hash                     # none | hash | text
```

The request (issue form, request page or MCP) names the profile, baseline `external`, the **audit table**, the
window (**from** / **to**, at most one hour), **filters** (one per line: `field=values` keeps, `!field=values`
leaves out; `^...` is a regex; e.g. `sources=superset,tableau`, `!users=svc_backup`, `states=FINISHED,FAILED`,
`min_wall_time=1s`; fields: users, sources, query_types, states, error_types, error_names, catalogs, client_tags,
resource_groups, trinonames, environments, server_addresses), **speed** and **multiplier** levels and the
**identity**, and whether queries are sent with their original **source** and **client tags** (`audit`, the
default) or without them (`ignore`). Run labels, notes ("What are you testing?"), the cluster's resource group configuration and caching
are stored with the run. From your machine, the same request:

```bash
export TRINO_PASSWORD=...        # the profile's login; OPA must allow it to impersonate the replayed users
uv run ldbench replay plan --profile my-trino --table lake.audit.trino_events \
    --from 2026-11-29T10:00:00Z --to 2026-11-29T11:00:00Z --filter 'sources=superset; !users=svc_backup'
uv run ldbench replay run --profile my-trino --table lake.audit.trino_events \
    --from 2026-11-29T10:00:00Z --to 2026-11-29T11:00:00Z --speed 1,1.5,2 --multiplier 1,2 --source-from ignore \
    --label rg-v2 --attr cache=on --attr worker_memory=16GB \
    --notes "adhoc hardConcurrencyLimit 20 -> 40" --resource-groups-file resource-groups.json
```

Run it again with another window (`--from` / `--to`, any hour of the table, at most one hour long), other speeds
or multipliers, or after changing the cluster (cache off, more worker memory, other resource groups), and give
every run the same attribute keys with their own values (`--attr cache=off`): runs you compare are lined up by key.
On the request form, a run label `key=value` is such an attribute. `ldbench runs annotate <run> --attr k=v
--remove-attr k` changes them later.

`replay plan` runs nothing: it shows how many queries the window has, what each filter removed, what the read-only
check skipped, the original concurrency per minute and the costliest SQL groups. The audit table is the one your
event listener writes (columns `metadata_queryid`, `createtime`, `metadata_query`, `context_user`,
`context_source`, `context_clienttags`, `context_catalog`, `context_schema_`, `context_querytype`,
`iometadata_output_table`, `statistics_*`, `failureinfo_*`, ...); `statistics_*` durations are read as seconds
(`time_unit: ms` in the profile if yours are milliseconds). With `iometadata_inputs` (the event's
`ioMetadata.inputs`, as JSON) the replay also knows what the original queries read from each table, including the
bytes Iceberg read from the file system cache; `statistics_physicalinputrows`, `statistics_internalnetworkbytes`,
`statistics_outputbytes`, `statistics_physicalinputreadtime`, `statistics_analysistime`,
`statistics_planningtime`, `statistics_executiontime` and `statistics_resourcewaitingtime` add the rest. Columns
your table lacks are left out of the comparison ("not measured"), never guessed.

What a replay does:

- reads the window, keeps one row per query id, and keeps only read queries: the query type must be SELECT,
  EXPLAIN or DESCRIBE without an output table, and the SQL is checked again (no `EXPLAIN ANALYZE` of a write, no
  CALL / SET / USE / DDL / DML, no pass-through `system.query`, no `EXECUTE`). Everything left out is counted
  by reason. A read-only service account is still recommended;
- runs a `SELECT 1` as every user first (impersonation); users that fail are listed and skipped (or the run
  fails with `strict_identity: true` in the profile);
- starts every query at its original offset divided by the speed, as its original user with its source, client
  tags, catalog, schema, time zone and client info, so resource group selectors and OPA see the same identity.
  `source_from: ignore` leaves the source to the client's default and `client_tags_from: ignore` sends only the replay
  tag (`--source-from ignore`, `--client-tags-from ignore`; request fields **Replay source from** and **Replay client
  tags from**), to see where the cluster's selectors send queries that do not name themselves;
  Session properties are not in the table; session property managers on the cluster still apply. Each query also
  gets the client tag `ldbench-replay=<run id>`, and rows with that tag are left out of later replays;
- per level (speed x multiplier) reports throughput, latency, queued time, harness start lag (high lag means
  the harness was the limit), cluster peaks, and the comparison with the original run: wall-time ratio, queries
  2x slower, queries that fail now but did not before, other row counts, and queries that landed in another
  resource group. A replay on another cluster than the recorded one is marked "different cluster";
- per level, where the time went (queued, resource wait, analysis, planning, execution, reading) and what was read
  from each table: queries, bytes, rows, read time, share of all bytes, bytes from the file system cache and from
  storage with the cache hit ratio (the hot tables), rolled up per catalog and schema. Load tests get the same;
- the window as it originally ran (from the audit table) is the default baseline of a replay: the report, the
  site, `load.json` (`compare_original`) and the MCP (`comparison_with_original`) put every replay of that window
  next to it, metric by metric and table by table. Cluster metrics (CPU, heap, JMX) exist only for the replays.

While a replay or load test runs, its progress (on the request's issue, in `get_my_benchmark_request` and in the
log) shows, besides queries done of planned, percent and time left, what is happening in the level: speed and
window, queries planned / started / finished and in flight, queries per second in the last minute, p95 wall,
queued and harness lag, CPU and data read so far with the file system cache hit ratio, the cluster's running /
queued / blocked queries, CPU, heap, memory pool and cache reads, and per resource group running, queued,
finished, failed and the average and p95 time in queue. It comes from the measurement job through the same
per-run progress token, and readers keep only known numbers and names.

A replay holds production user names, resource groups and SQL templates (no literal values with `store_sql: hash`).
It is published where the deployment publishes its runs: an on-prem deployment's own site.

### Reading the results and resource groups

- **Per level**: queries per second, the time between two queries of a user (without think time), p50 / p95
  [95% interval] / p99, queued p95, harness lag p95, peak running / queued, CPU, heap, GC, spill, data read and the
  file system cache hit ratio, and a list of what went wrong (failures, rejections, timeouts, a restart of the engine,
  queue time over a quarter of the wall time, heap over 90%).
- **Resource groups**: per group and level, the configured limits (from the variant, the request's resource group
  configuration, or the cluster's JMX for groups with `jmxExport: true`), peak and mean running and queued
  queries, the share of time the group was at its concurrency limit and had a queue, and its queries' count,
  rejections, queued and wall percentiles and CPU. The run page charts running and queued over time per group,
  one line per run. Running and queued per group come from `system.runtime.queries`, so they work without
  `jmxExport`. The harness's own sampling queries use the source `ldbench-telemetry`; give them a selector of their
  own (as `variants/resource-groups.yaml` does) so they never take a slot of a limited group.
- **Over time**: per level, charts of queries finished and started per second, p95 wall and queued time, failures,
  running / queued / blocked queries, CPU load and cores, heap, memory pool, query memory, splits, data read per
  second, and the file system cache hit ratio with bytes read from cache and from storage (from Trino's
  `alluxiocachestats` JMX beans and each query's `bytesReadFromCache` / `bytesReadExternally`), and per resource
  group the p95 time in queue.
- **Who felt the change**: per user, source, resource group and SQL group, every run side by side (and the original
  window of a replay): total, queued and running time at p50 / p90 / p95 / p99, CPU and peak memory, share of the
  CPU and of the time spent queued, the same over time, and the latency curve of the level. For example, with no
  limit one heavy user fills the cluster and everyone's p50 and time in queue grow; with a resource group limit on
  that user the others get faster and the heavy user waits. Change one thing per run (resource groups, memory, CPU,
  workers, version, a session or catalog setting) and describe it with `--attr`. The MCP returns it as
  `experience_comparison` in `compare_load_runs` and section `experience`.
- **Drill down**: per level the slowest queries, the longest in queue, the most data, the most CPU, the failed, and
  for replays the ones much slower than originally; and every query broken down by resource group, source, user,
  SQL group and status.
- **SQL groups**: statements that differ only in literals are one group; the report ranks them by CPU (by wall time
  when an engine does not report CPU), with their share in the original run for replays.
- **Side by side**: runs with the same `workload_id` did the same work. On the site: **Runs of this workload** on
  the run page (or Compare with a load run), choose runs or a label, or "every replay" to compare replays of
  different windows. The page lines up the runs' attributes by key, overlays every chart (one line per run), and
  shows what changed against the first run (the largest changes, or every metric, green better and red worse). From your machine: `ldbench report --workload
  <id> --results-dir results --label rg-v2` (or `--same-as <run>`). Both list the cluster profile fields that
  differ. `ldbench runs annotate <run> --label x --add-notes "..."` adds labels and notes later.
- **Downloads for agents and notebooks**: every load and replay run has `load.json` (everything the run page shows)
  and `events.csv`, `telemetry.csv`, `resource_groups.csv`, `sql_groups.csv`, `tables.csv`, next to `result.json` on the site
  (and in the run directory; `ldbench runs export <run> [--workload <id> --out DIR]`). The MCP tools
  `get_run_summary` / `get_unlisted_run_summary` return the analysis and these download URLs (sections `timeline`
  and `queries` for the series and the drill-down), `compare_load_runs` compares 2 to 6 runs (attributes and
  cluster settings that differ, every metric per level and resource group against the first run with its change,
  and the largest changes), `list_published_runs(kind="load" | "replay", workload_id=...)` finds them. So an agent
  can open a replay with `open_benchmark_issue` (run labels `cache=off`), follow it with
  `get_my_benchmark_request`, and compare it with the earlier run.

## Exploring results

- **Releases**: how the times change from release to release, on the start page per benchmark and on the page of a query.
  It has the runs of official releases (Trino's numbers, exact DuckDB and DataFusion releases) with the default variant.
  A target with settings of its own (`config`, `session`, `catalog`, `jvm`, `resource_groups`, `cluster`) and a run with
  access control do not count: their times are not those of the release as it comes.
  Every series is of one engine, machine class, scale factor and layout. With several engines the page shows one at a
  time: choose it next to the other filters.
- **Runs**: every published run; filter by benchmark, profile and kind, sort by change,
  improvements, regressions or total time.
- **Explore queries**: every query of every comparison; find the biggest improvements and
  regressions, filter by plan changes, and see the distribution of changes.
- `data/runs.json` and `data/queries.json` on the site hold the same data for your own analysis.

### Your own private site

`ldbench publish-private-site` puts runs you measured yourself on a site of your own, behind your Cloudflare login:

```bash
uv run ldbench publish-private-site results/<run_id> --results-repo https://github.com/acme/bench-results --dry-run
```

It adds the run to a private repository or a folder, builds the site (with fonts bundled locally so the browser makes no
third-party requests), scans every built file — including compressed `.gz`, `.bz2`, `.xz`, `.zip` and `.br` files — for
keys, tokens, passwords, AWS account IDs, private addresses, e-mail addresses, home folders and any custom words listed
in `--forbid-words FILE` (`LDBENCH_FORBID_WORDS`, one per line, `#` comments ignored). Any finding stops the command
before anything is deployed and names only the file and kind, never the matched value.

Before deploying, it reads the Cloudflare Access application and its policies from the Cloudflare API and refuses a
missing policy, a `bypass` rule, or an `everyone` rule without a restricting `require` rule. After deploying, it probes
every kind of path without a login (`/`, `/index.html`, `/data/index.json`, `/data/runs.json`, `/data/meta.json`,
`/mcp`, a static asset and a run result) and replaces the Worker with one that refuses everything if any path answers.

**Offline dry run** (no network after preparing `node_modules` once):

```bash
npm ci --prefix web/bench --ignore-scripts --no-audit --no-fund
npm ci --prefix src/ldbench/templates/private-site/wrangler --ignore-scripts --no-audit --no-fund
uv run ldbench publish-private-site results/<run_id> --results-repo ~/bench-results --dry-run --offline
```

`--dry-run` builds and scans everything without pushing, deploying or contacting Cloudflare. `--offline` requires
`--dry-run` and a local results folder. Setup, settings and exit codes: [install: Without GitHub
Actions](install.md#without-github-actions).

## Cluster profiles

Requests choose a reviewed cluster profile; nobody sets worker counts, memory or Trino
properties in a request. Profiles live in `src/ldbench/profiles/clusters/`:

| profile | status | what it is |
|---|---|---|
| `colab-highmem` | available | Google Colab High-RAM CPU runtime (8 vCPU, 50 GB), paid with the owner's Colab compute units |
| `gh-standard` | available | free GitHub runner, single node, 10 GB |
| `gh-distributed` | available | same runner, coordinator + 2 workers (distributed plans, not scaling) |
| `oci-a1-arm` | planned | Oracle Cloud Always Free Ampere A1 VM, dedicated |
| `large-vm` | planned | dedicated 32 vCPU / 128 GB VM |
| `k8s-4-workers` | planned | Kubernetes, coordinator + 4 workers, S3 + REST catalog |

To add a profile, a settings variant or a preset (hosted or on-prem), follow
[adding a profile](profiles.md).

The machine class shown in reports includes the profile, so results from different profiles
are never compared or charted together. See [funding.md](funding.md) for getting the planned
hardware.

### How the planned profiles work

- `large-vm` / `oci-a1-arm`: a VM registered as a self-hosted runner with the profile's label.
  Same code path as GitHub runners.
- `k8s-4-workers`: cluster type `kubernetes` in a namespace of a sponsored cluster, with the namespace's
  service account as the repository secret `LDBENCH_KUBECONFIG` (see "Running on Kubernetes"). Tested on
  local kind clusters; the profile itself waits for hardware.

## Running on Kubernetes

Cluster type `kubernetes` deploys Trino into one namespace of a Kubernetes cluster with nothing but a
service account that may act in that namespace. The same profile works for hosted requests (GitHub, a
GitHub-hosted or self-hosted runner) and on-prem (GitLab or GitHub, air-gapped, see
[install.md](install.md#trino-in-a-kubernetes-namespace)). The cluster owner keeps control: no cluster-wide rights, a quota,
a token with an expiry, and revocation by deleting one role binding.

### Granting access (cluster admin, once)

```bash
deploy/kubernetes/access/grant.sh -n ldbench -d 720h --cpu 80 --memory 320Gi \
  --registry-auth registry-login.json -o ldbench.kubeconfig
```

`registry-login.json` holds the login of one registry, read-only if it has such logins. Do not pass your own
`~/.docker/config.json`: whoever holds the kubeconfig can read the pull secret, with every login in it. This makes one:

```bash
DOCKER_CONFIG=$(mktemp -d) sh -c 'docker login registry.internal && cp "$DOCKER_CONFIG/config.json" registry-login.json'
```

Check that the file has an `auth` value; Docker Desktop can keep the login in a store of its own instead.

This creates the namespace, the service account `ldbench-deployer` with the role in
`deploy/kubernetes/access/rbac.yaml`, a ResourceQuota and LimitRange (`--cpu` / `--memory`), the pull secret
`regcred` of a private registry (`--registry-auth`, optional), and writes a kubeconfig that holds only a token
of that service account (`kubectl create token`, valid for `-d`; run it again to rotate). The role covers what
Helm and the stack need in the namespace (Deployments, Services, ConfigMaps, Secrets, PVCs), reading pods,
logs and events, and port-forwards. It does not cover `pods/exec`, RBAC, Jobs or anything outside the
namespace. The script also locks the namespace down, because a role that may create Deployments and Secrets
could otherwise reach further:

- Pod Security `baseline`: no privileged, hostPath or hostNetwork pods, so nothing reaches the nodes;
- `access/policy.yaml` (ValidatingAdmissionPolicy, Kubernetes 1.30+): no service-account-token Secrets (they
  would never expire), no pods running as the service account, and only ClusterIP Services without external
  addresses. On an older cluster the script stops; add the same rules with Kyverno or Gatekeeper, then pass
  `--without-admission-policy`;
- `access/network.yaml`: the services (Trino, storage, catalog and OPA, none with authentication) accept
  connections only from the namespace's own pods; port-forwards still work, and `--allow-from-namespace`
  admits a CI runner in the cluster;
- `access/network-egress.yaml`, only with `--restrict-egress`: pods reach each other and the cluster's DNS and
  nothing else. Without it, pull-request code in a Trino pod can open connections to your internal network and, on
  many clouds, to the node's metadata address. Use it for runs of code you do not trust, except with your own S3
  storage (`stack: {mode: external}`) or a node-local DNS cache, which it blocks: there, write a policy that names
  their addresses. Like every NetworkPolicy it needs a network plugin that enforces them;
- pods get no API token unless they ask (the namespace's default service account mounts none).

Whoever holds the kubeconfig can read the namespace's Secrets, including the registry pull secret. Revoke
with `kubectl delete rolebinding ldbench-deployer -n ldbench`; the next API call fails. Running the script
again issues a new token, but the old one stays valid until it expires.

Hosted: store the file as the repository secret `LDBENCH_KUBECONFIG`
(`gh secret set LDBENCH_KUBECONFIG < ldbench.kubeconfig`). On-prem GitLab: a CI/CD variable of type File with
that name.

### The cluster profile

```yaml
cluster:
  type: kubernetes
  workers: 4
  namespace: ldbench
  kubeconfig_env: LDBENCH_KUBECONFIG   # the variable holding the kubeconfig (its text or a file path)
  access: port-forward                 # service: ldbench runs inside the cluster
  stack: {mode: namespace, storage: 500Gi}   # or mode: external with LDBENCH_STACK=external (your S3)
  image_pull_secrets: [regcred]        # private registry
  pod_security_context: none           # OpenShift (restricted SCC picks the uid); default uid/fsGroup 1000
  helm_values: {coordinator: {nodeSelector: {pool: bench}}}   # anything else the chart takes
  loader: {workers: 0}                 # the cluster that writes datasets, when smaller than the measured one
resources: {memory: 64Gi, cpus: 16}   # per pod, as request and limit
```

All keys are described in `src/ldbench/kube/__init__.py`; `deploy/kubernetes/cluster.yaml` is a starting
point for `--cluster` on the command line. What a run does:

1. **Lock.** A run holds the namespace (ConfigMap `ldbench-lock` with a heartbeat); a second run waits for it
   (`lock_timeout`, default 4 h). A lock that did not change for 10 minutes while a run waits was left by a killed
   run and is taken over, by one waiting run only; what the killed run left (its release, its OPA) is removed. A run that
   finds its lock taken, or cannot renew it for 7 minutes, stops and leaves the namespace alone.
2. **Stack.** With `mode: namespace`, SeaweedFS and the Iceberg REST catalog run in the namespace on two
   PersistentVolumeClaims, with random S3 keys kept in a Secret; datasets stay there between runs. Dataset
   manifests are stored with the data, so a fresh runner reuses what an earlier one built.
3. **Datasets.** A loader release in the namespace writes missing datasets (`loader:` sizes it; the loader
   needs pods of about 10 GB).
4. **Measurements.** Each configuration gets a fresh Helm release of the official Trino chart, vendored in
   `src/ldbench/kube/charts/` (no chart repository needed). The pods run ldbench's rendered
   `config.properties`, worker config, `jvm.config`, catalogs, access control and resource groups as
   `/etc/trino`, the same files docker clusters mount, so benchmark and variant `config` / `jvm` /
   `catalog` / `resource_groups` overrides apply. All of these are Secrets, together with the other files of the
   image's `/etc/trino`. `result.json` records the Helm values (`deployment`) with secret settings masked and the
   image's files by name only. Before installing, ldbench checks
   the namespace's quota and fails at once when the pods would not fit. The node of every pod is recorded
   (`effective_config.cluster.placement`); pin pods with `helm_values` (affinity) when placement matters.
5. **Access control.** OPA runs as a Deployment in the namespace with the benchmark's policy, so access
   control profiles and variants work as on docker.
6. **Teardown.** Pod logs are saved next to the rendered files (`.ldbench/engines/<config>/`) and the release
   is uninstalled, also when the run fails or gets SIGTERM or Ctrl-C. A CI system ends a cancelled job after
   some seconds (GitHub: 10), often before Helm is done. The workflows therefore end with
   `ldbench request cleanup --stop`: it ends the job's run if it is still going, removes the release and OPA it left
   and gives the lock back, if the lock is still that run's. Without `--stop`, for use by hand, it leaves runs that are
   still going alone. When something could not be removed, the lock stays and the command fails; run it again. In GitLab this needs GitLab 17 and Runner 16.11 or newer: older ones skip `after_script` in a cancelled
   job. Without it (a lost runner, `kill -9` on your machine), the next run removes them after the 10 minutes of the
   lock. The storage and the datasets always stay.

With `access: port-forward` queries pass through the API server: wall times include that hop; CPU time, input
bytes and plans do not. For large scale factors prefer a runner inside the cluster (`access: service`), as
the raw data of a dataset is uploaded through the forward too.

**Images.** Release targets use `trinodb/trino:<n>`, or `<LDBENCH_IMAGE_REGISTRY>/trinodb/trino:<n>` on a
private registry; `image:<ref>` targets run any pre-built image; pull-request and branch targets are built
on the runner and pushed to the image cache (`LDBENCH_IMAGE_CACHE`), which the cluster must be able to pull
(make the GHCR package public, or give the namespace a pull secret for it).

**Hosted workflow.** For kubernetes profiles `bench-job.yml` builds source targets in a step without the
kubeconfig (`ldbench request prepare`), then runs the request with `LDBENCH_KUBECONFIG`, `LDBENCH_RESOLVED`
and `LDBENCH_NO_BUILDS=1`, so code under test never runs next to the credential. Untrusted (auto-approved)
runs never get it, and kubernetes profiles cannot be auto-approved. The GitHub dataset cache is not used: the
datasets live in the namespace.

Not covered: profile mode (it attaches with `docker exec`, which the service account cannot do).

### Trying it on kind

```bash
kind create cluster --name ldbench --kubeconfig ~/.kube/kind-ldbench
KUBECONFIG=~/.kube/kind-ldbench deploy/kubernetes/access/grant.sh -n ldbench --cpu 20 --memory 32Gi \
  -o /tmp/ldbench.kubeconfig
export LDBENCH_KUBECONFIG=/tmp/ldbench.kubeconfig   # from here on only the service account
uv run ldbench compare 482 484 -b tpch -q quick --memory 5g --cpus 4 --cluster deploy/kubernetes/cluster.yaml
uv run ldbench load 484 -b tpch -q quick --users 1,4 --duration 1m --memory 5g --cpus 4 \
  --cluster deploy/kubernetes/cluster.yaml
```

Keep kind's kubeconfig separate (`--kubeconfig`) so your default context is not changed. Release images
are pulled by the kind node from Docker Hub.

### Trying it without internet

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

## Your own S3 storage and catalog

`LDBENCH_STACK=external` runs on existing S3 storage and an existing Iceberg REST catalog instead of the local
SeaweedFS. Any cluster type that ldbench starts can use it (Kubernetes: `stack: {mode: external}`).

```bash
export LDBENCH_STACK=external LDBENCH_CATALOG_URI=https://catalog.example.com
export LDBENCH_WAREHOUSE_BUCKET=acme-bench-warehouse LDBENCH_RAW_BUCKET=acme-bench-raw LDBENCH_S3_REGION=eu-west-1
uv run ldbench compare 482 484 -b tpch --build-dataset
```

- **Endpoint.** Without `LDBENCH_S3_ENDPOINT` this is AWS S3 in that region, over TLS. For other storage set the
  endpoint (`https://...`); `LDBENCH_S3_PATH_STYLE` is `true` with an endpoint and `false` without one unless you
  set it.
- **The harness's credentials.** `LDBENCH_S3_ACCESS_KEY` and `LDBENCH_S3_SECRET_KEY`, with
  `LDBENCH_S3_SESSION_TOKEN` for temporary keys. Without them the standard AWS credential chain applies: `AWS_*`
  variables, a profile, web identity, a container or instance role. Prefer the chain for runs longer than a
  temporary key lives.
- **Trino's credentials.** No Trino version has a setting for a session token, so ldbench never writes a temporary
  key into a catalog file. Trino gets `LDBENCH_S3_ENGINE_ACCESS_KEY` / `LDBENCH_S3_ENGINE_SECRET_KEY` if set, else
  the harness's key when it is a long-lived one. In every other case, and with
  `LDBENCH_S3_ENGINE_CREDENTIALS=chain`, it uses the AWS credential chain of the machine it runs on (instance role,
  or web identity on EKS), so that machine needs a role of its own; the harness's variables are not passed on. On
  EC2, Trino in a container reaches the instance role only when the instance allows two metadata hops
  (`HttpPutResponseHopLimit=2`) or the container uses the host's network.
- **The catalog** is called without a login. It needs its own access to the warehouse bucket.
- **Datasets stay.** Each has a manifest next to the data (`ldbench-datasets/` in the raw bucket), so a run on a new
  machine finds it. ldbench does not own these tables: a run stops, without changing anything, when the manifest
  cannot be read, when it does not match the tables or this version's layout, or when there are tables without a
  manifest. Only `ldbench dataset build --force` replaces them. A build puts the generated files in a folder of its own
  in the raw bucket (`<benchmark>/sf<n>-<id>/`) and deletes it at the end; a killed build leaves it there.
- **Results** say `AWS S3` with the region, or `S3-compatible (external)`, instead of SeaweedFS, and count as another
  machine class than runs on local storage. Endpoints, bucket names, AWS identities and keys are taken out of
  `result.json`; the log of the run can still show endpoints and bucket names.

The summary of every run lists each query's first execution on the freshly started engine next to the measured ones
after it. This matters most here: the first read of a table's metadata and files goes to the storage. Existing numbers
do not change; with `--warmup 0` the first execution is still one of the measured ones.

Tested with an external SeaweedFS and Iceberg REST catalog, not on AWS itself.

## Servers that your own scripts start

With `cluster.type: command`, a cluster profile names scripts that start Trino on your infrastructure (cloud servers,
Terraform, Ansible) and remove it again. A request can only pick the profile, never a script, and such a profile always
needs a maintainer's approval.

```yaml
cluster:
  type: command
  workers: 2
  url: http://trino.example.com:8080   # or the deploy script writes it to $LDBENCH_CONFIG_DIR/coordinator-url
  deploy: ./deploy.sh
  teardown: ./teardown.sh              # must also succeed when nothing is there (any more)
  verify_teardown: ./verify.sh         # optional: exit code 0 only when nothing is left
  restart: ./restart.sh                # optional: one deployment for several configurations
  teardown_attempts: 3                 # the default, like the two below
  teardown_timeout: 15m                # for each script of one attempt
  max_lifetime: 6h                     # from the deploy to LDBENCH_EXPIRES_AT
```

| variable | what the scripts get |
|---|---|
| `LDBENCH_RUN_ID` | the id of the run, to find its servers. Set it yourself to know it in advance, else ldbench makes one per run |
| `LDBENCH_DEPLOYMENT_ID` | a random id of this one deployment, always made by ldbench. Tag everything with it, and remove and check only what carries it |
| `LDBENCH_EXPIRES_AT` | UTC time (`2026-01-31T18:00:00Z`) after which the servers may be removed by anybody. Set it yourself when the whole run must be over by then: no deployment of the run gets a later time |
| `LDBENCH_CONFIG_DIR` | folder with the rendered `config.properties`, `worker-config.properties`, `jvm.config` and `catalog/` |
| `LDBENCH_ENGINE` | the engine's name: `trino`, `duckdb`, `datafusion` or that of a plugin |
| `LDBENCH_IMAGE`, `LDBENCH_VERSION`, `LDBENCH_LABEL` | the engine's image, its version, the configuration |
| `LDBENCH_OPA_IMAGE` | the image of the OPA to start, see [below](#opa-on-your-own-servers); empty: start none |
| `LDBENCH_PYTHON` | only for DuckDB and DataFusion: the version of Python that their server needs |
| `LDBENCH_WORKERS`, `LDBENCH_MEMORY`, `LDBENCH_CPUS` | size of the cluster and of each server |

- **Two ids.** Two runs can have the same `LDBENCH_RUN_ID` by mistake, for example from one `tmux` session. A teardown
  that filters by it alone would then remove the servers of the other run, so filter by `LDBENCH_DEPLOYMENT_ID`.
- **Teardown.** It runs when a configuration is done, when a deploy fails or Trino does not get ready, and on SIGTERM,
  SIGINT and SIGHUP (Ctrl-C, a closed terminal), where a running deploy script is stopped first. More
  signals do not cut it short, and neither does a terminal that closes: after the first signal, the output of the
  scripts goes to `teardown-<run id>.log` in `LDBENCH_HOME`. When it or `verify_teardown` fails, it is tried again after 15 seconds, one minute and
  then every two minutes, `teardown_attempts` times, and as often once more at the end of the run.
- **When it still fails**, the log says so with both ids, no further cluster is deployed, and `deployments` in
  `result.json` and the summary record it. The results are written and published, but ldbench exits with code 80, so
  that a CI job is not green while servers cost money.
- **A killed ldbench** runs no teardown, and a cancelled CI job kills it: GitHub signals only the shell of the step and
  ends the rest within 10 seconds. `ldbench request cleanup` on the same machine then runs the profile's teardown and
  verify scripts with the same ids, from a note in `LDBENCH_HOME`. The workflows of this repository do that
  in a step with `if: always()`, with `--stop`, which first ends the job's run if it is still going. It also tries a
  teardown again that failed, and leaves runs alone that are still going or belong to another machine. The note stays
  until the teardown worked. It holds no commands, so this works for reviewed profiles, not for a cluster file given
  with `--cluster`.
- **A dead machine** cannot clean up, so let the servers stop themselves at `LDBENCH_EXPIRES_AT`.
- **One deployment for several configurations.** With `restart`, the servers stay for the next configuration with the
  same cluster and resources. The script gets the new variables, must replace the image and the configuration, and
  return after the old Trino has stopped. ldbench checks that the coordinator is younger than the restart, but not the
  workers: a script that leaves an old worker running would mix two configurations. Results are then not from a fresh
  cluster each, and the summary says so. The dataset loader uses the same servers when they have at least 10 GB
  (`resources.memory`) and the profile has no `loader` section, else servers of its own.
- **No servers that wait.** When the next configuration does not use the servers that stayed, because it runs
  elsewhere (another cluster, or a process on this machine like DuckDB) or needs another size, they are torn
  down before it starts. When that teardown fails, nothing is deployed any more: configurations that need
  servers are recorded as not started, the others still run.
- **Several rounds.** A run that alternates between servers and something else deploys again in each round,
  and the log says so. The same happens in one round when the targets that share servers are not next to each
  other. `rounds: 1` with those targets in a row, or a run of their own, deploys once. The trade-off: rounds
  take turns so that a change over time (a busy cloud, a warmer cache) hits all configurations alike, and
  without them it can look like a difference between two configurations.
- **Several engines on the same servers.** `restart` also works from one engine to another, if both have the
  same `cluster` section and resources. This is for engines that can run on a command cluster: Trino,
  [DuckDB and DataFusion](#duckdb-and-datafusion-on-a-server-of-their-own), and plugins with the capability `command`.
  One `restart.sh` for Trino and a plugin,
  where `list-servers.sh` prints the coordinator first:

```bash
#!/usr/bin/env bash
set -euo pipefail
stop_engine() { ssh "$1" docker rm -f engine; }
start_engine() {   # server, its main configuration file
  ssh "$1" "rm -rf engine-config && mkdir engine-config"    # nothing of the engine before stays
  case "$LDBENCH_ENGINE" in
    trino) scp -r "$LDBENCH_CONFIG_DIR/jvm.config" "$LDBENCH_CONFIG_DIR/catalog" "$1:engine-config/"
           scp "$LDBENCH_CONFIG_DIR/$2" "$1:engine-config/config.properties"
           ssh "$1" ./start-trino.sh "$LDBENCH_IMAGE" ;;
    acme)  scp -r "$LDBENCH_CONFIG_DIR/." "$1:engine-config/"
           ssh "$1" ./start-acme.sh "$LDBENCH_IMAGE" ;;
    *) echo "unknown engine $LDBENCH_ENGINE" >&2; exit 1 ;;
  esac
}
servers=$(./list-servers.sh "$LDBENCH_DEPLOYMENT_ID")
for s in $servers; do stop_engine "$s"; done    # the old engine is gone everywhere before the new one starts
config=config.properties                        # of the coordinator
for s in $servers; do start_engine "$s" "$config"; config=worker-config.properties; done
```

`deploy.sh` needs the same `case`: any of the engines can be the first one on new servers.

[`deploy/aws-ec2-k3s/`](../deploy/aws-ec2-k3s/README.md) is an example for AWS. It has not been run on AWS yet, and it
starts no OPA.

### OPA on your own servers

For Trino with [access control](#benchmarking-access-control-opa), the scripts start OPA on the coordinator's server.
Say so in the profile with the address at which the coordinator finds it:

```yaml
cluster:
  type: command
  opa_url: http://127.0.0.1:8181
```

Then add OPA to the `deploy` and `restart` scripts, here for the server `$1` with the private address `$PRIVATE_ADDRESS`:

```bash
ssh "$1" "docker rm -f opa"                    # the one of the configuration before, always
if [ -n "$LDBENCH_OPA_IMAGE" ]; then
  # the coordinator mounts it as /etc/trino/access-control.properties, the workers do not need it
  scp "$LDBENCH_CONFIG_DIR/access-control.properties" "$1:engine-config/"
  scp -r "$LDBENCH_CONFIG_DIR/opa" "$1:engine-config/"
  # policy queries only from this server; the second address only has /health and /metrics, for ldbench
  ssh "$1" "docker run -d --name opa --network host -v \$PWD/engine-config/opa:/policy:ro $LDBENCH_OPA_IMAGE \
    run --server --addr=127.0.0.1:8181 --diagnostic-addr=$PRIVATE_ADDRESS:8282 --log-level=error /policy/policy.rego"
  echo "http://$PRIVATE_ADDRESS:8282/metrics" >"$LDBENCH_CONFIG_DIR/opa-metrics-url"
fi
```

- **Checks.** ldbench does not measure when it cannot read these metrics, when Trino answers a first query without asking
  OPA, or when the old OPA still runs after a restart to a configuration without access control.
- **CPU.** With CPU meters, give OPA one of its own: `_cpumeter.py ... --match 'opa run'` and a line
  `sidecar opa <address>:<port>` in `cpu-meters`. Without that line no `engine_cpu_ms` is reported, because it would miss
  OPA. OPA's requests and memory (`opa_requests`, `opa_memory_bytes`) come from its metrics.
- **Teardown** removes OPA with the servers. ldbench has no step of its own for it.
- **Engines that enforce the rules themselves** (profile `rules`) need none of this: they write their rules to
  `$LDBENCH_CONFIG_DIR` with the rest of their configuration, and `LDBENCH_OPA_IMAGE` is empty.

## Running on Google Colab

The `colab-highmem` profile runs the measurements on a Google Colab runtime instead of the GitHub
runner: twice the cores and three times the memory of a free runner, so SF10 fits comfortably. Pick
it in the issue form like any other profile. After approval the GitHub job:

1. builds pull-request and branch targets on the GitHub runner (Colab cannot run docker) and pushes
   them to the image cache `ghcr.io/<owner>/ldbench-trino`, in a step of its own
   (`ldbench colab prepare`) that does not have the Colab credential, so code under test never runs
   next to it;
2. allocates a runtime with the official [Colab CLI](https://github.com/googlecolab/google-colab-cli)
   (`colab new --high-mem`), uploads this repository and the request;
3. runs the request there with the **process runtime**: Colab has no container support (no
   namespaces, bridges or overlay mounts), so the stack, OPA and Trino run as ordinary processes from
   the same published images, unpacked by `src/ldbench/images.py`. Trino gets the image's JDK,
   launcher and configuration; `resources.memory` becomes `-XX:MaxRAM` so the heap is sized as in a
   container of that size;
4. streams the run log into the job log, downloads the results (and the logs as `colab-logs/`), and
   releases the runtime with `colab stop`, also when the job fails, times out or is cancelled.

Several requests run at the same time, each on its own runtime. Colab Pro allows three High-RAM
CPU runtimes at once (measured 2026-11-29); a fourth request waits for one to be released,
retrying every minute for up to 90 minutes (`LDBENCH_COLAB_WAIT_MINUTES`), and stops waiting
earlier when less than an hour of the job would be left. Waiting costs no compute units, only a
GitHub runner.

What it costs and what it does not cover:

- Compute units of the account behind the credential, for the whole run (dataset build included:
  Colab runs build their dataset on the VM, the GitHub dataset cache is not used): about 0.26 units
  per runtime hour for High-RAM CPU (measured 2026-11-29), so a quick TPC-H SF1 comparison costs
  a few hundredths of a unit. `colab usage` shows the balance and the rate.
- The machine can change between sessions. Targets in one run are always comparable; across runs,
  results are grouped by CPU model like any other machine.
- Single node only; no profile mode flame graphs (async-profiler attaches to containers); no JMH.
- Pull-request and branch targets need the image cache package to be **public** (Package settings
  -> Change visibility), because the VM pulls them without credentials: no GitHub token is ever sent
  to the VM, which runs the code under test.

Automated use of a Colab runtime is subject to Colab's
[terms of service](https://research.google.com/colaboratory/tos_v6.html), which the Colab CLI points to;
read them before enabling the profile.

### Setting it up (repository owner, once)

1. Install the Google Cloud CLI and create application default credentials with the Colab scope
   (the account whose compute units are used):

   ```bash
   gcloud auth application-default login --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
   ```

2. Store the file as the repository secret `COLAB_ADC_JSON`:

   ```bash
   gh secret set COLAB_ADC_JSON < ~/.config/gcloud/application_default_credentials.json
   ```

3. Make the `ldbench-trino` package public (only needed for pull-request and branch targets).

The credential is a refresh token for that Google account with the `cloud-platform` scope: anyone who
can change workflows in the repository can use it. Only the benchmark job's Run and release steps
receive it, and only for Colab profiles. Revoke it with `gcloud auth application-default revoke`.

To try the Colab path from your machine: `LDBENCH_COLAB_AUTH=adc uv run ldbench request run
request.json -o results` with a `colab-highmem` request (the Colab CLI's own login works too: leave
`LDBENCH_COLAB_AUTH` unset and run `uvx --from google-colab-cli colab sessions` once to sign in).

### The process runtime elsewhere

`LDBENCH_RUNTIME=process` (or no `docker` on the PATH) runs everything the same way on any Linux
machine without containers. Processes, pids and logs are under `$LDBENCH_HOME/procs/`, unpacked
images under `$LDBENCH_HOME/images/`. `LDBENCH_REGISTRY_MIRROR=mirror.gcr.io` reads Docker Hub
images through Google's mirror (the Colab driver sets it: Docker Hub limits anonymous pulls per IP).

## Running locally (optional, for development)

```bash
uv sync
uv run ldbench stack up
uv run ldbench dataset build -b tpch --sf 1            # --loader-memory needs at least 9g (default 10g)
uv run ldbench queries -b tpcds -m 'avg\s*\('          # list a selection
uv run ldbench compare 483 484 -q q01,q06 -n 2         # Trino releases 483 vs 484; any targets, any options
```

### Trino and DuckDB in one run

```yaml
# uv run ldbench run compare.yaml
benchmark: tpch
scale_factor: 1
resources: {memory: 10g, cpus: 4}
targets:
  - {name: trino, source: "484"}
  - {name: duckdb, engine: duckdb, source: "2.0.1"}    # an exact release, or latest
```

DuckDB reads the same Iceberg tables through the same REST catalog and storage. ldbench installs each version once
below `$LDBENCH_HOME/duckdb` (the package from PyPI, the extensions `iceberg`, `httpfs` and `avro` from DuckDB's
repository) and records versions, commits and hashes in the results. Releases before 1.5.4 return wrong rows for some
of these tables and are refused. `config` takes the settings listed in `engines/duckdb/__init__.py` (`SETTINGS`).

What to know before reading the numbers:

- **One node.** DuckDB has no workers; a run with workers refuses it. Compare it with a single-node Trino
  (`workers: 0`), and do not read the result as a statement about clusters.
- **Wall time.** DuckDB runs in a process of its own, and its time goes from the call until all rows are Python values
  in that process. Trino's time also has HTTP and JSON between the server and the client. For short queries and large
  results that is a visible part of the difference. It is smaller when DuckDB runs
  [on a server of its own](#duckdb-and-datafusion-on-a-server-of-their-own): then it is timed like Trino.
- **CPU and memory.** Both get `resources`. Trino in Docker gets a share of all CPUs and the kernel's memory limit.
  In the process runtime (no Docker) nothing enforces Trino's limits: it sees `cpus` processors but can use more CPU
  time, and `memory` only sizes its heap. DuckDB always runs as a process, bound to that many CPUs with as many
  threads, and is ended when it uses more than `memory` (checked every 10 ms). Its own `memory_limit` is 80% of that.
  It spills to disk, up to 10 times `memory` or 90% of the free disk, whichever is less
  (`max_temp_directory_size`).
- **Restarts.** A query that ends the DuckDB process fails; the next one starts a new process with cold caches. The
  summary and the report say how often that happened and why.
- **Load tests.** All users share one DuckDB process: its CPUs, its memory and its caches. DuckDB has no queue and no
  resource groups: every query starts at once, and each of them uses all threads. So with more users the queries get
  slower, while the queries per second stay about the same as soon as the CPUs are busy. When the queries together
  need too much memory, two things can happen. DuckDB reaches its own `memory_limit` and refuses more to single
  queries: they fail and count as `rejected`, the others go on. Or the process uses more than `memory` before that: it
  ends, and all queries that run fail as `engine_restarted` ([restarts](#load-tests-of-other-engines)). `process_cpu_ms` and the peak memory count the whole process, so they are
  missing while more than one session is open. Each session has a schema of its own for the views that a query creates.
  Statements that change what all sessions share (`SET`, `PRAGMA`, `ATTACH`, `LOAD`, `INSTALL`, functions such as
  `enable_logging`) are refused, and so is `EXPLAIN` of anything but a `SELECT`.
- **Warm-up.** The same for all: `warmup` runs of each query that do not count. Trino needs them more (JIT compiler).
- **Caches.** Both keep file data in memory by default (Trino's image up to 2 GB), so after a warm-up they may read
  nothing from storage. To compare them reading from storage, turn off both:

  ```yaml
  targets:
    - {name: trino, source: "484", catalog: {iceberg: {iceberg.metadata-cache.enabled: "false"}}}
    - {name: duckdb, engine: duckdb, source: "2.0.1", config: {enable_external_file_cache: false}}
  ```

  Taking the cache manager out of Trino's `config` is not enough: 484 then keeps a cache with default settings. To
  check a run, look at the executions in `result.json`. Trino with the cache has `scan_bytes_read_cache`, at least for
  tables with files up to 8 MB; without it that is missing. `scan_bytes_read_storage` counts all files since Trino 484;
  up to 483, and in results of older ldbench versions, it leaves out those that no cache reported. DuckDB 1.5
  has the same `scan_bytes_read_storage` in every execution, not 0 after the first. DuckDB 2 does not say; its
  `settings` show the option, and it still keeps a few KB of metadata.
- **Statistics.** Planning and analysis time come from DuckDB's profile, spilled bytes only from 2.0, bytes read from
  storage only from 1.5: 2.0 also counts the catalog's answers and its spill files. The number of 1.5 has the data
  files but not the Iceberg manifests. In load tests, 2.0 has no statistics for
  queries that return 2000 rows or more.
  DuckDB does not report CPU time or input rows as Trino defines them, so the report shows none. `process_cpu_ms` in
  `result.json` is the CPU time of its process as the operating system measures it.
- **Different answers.** The summary lists queries whose rows differ between the engines. On ClickBench expect about
  15 of the 43 (15 to 17 in a test with generated data) without either engine being wrong: their `LIMIT` cuts
  through rows with equal sort values, or they have no `ORDER BY`, and each engine picks other rows. The summary
  says so for queries with a `LIMIT`. ldbench refuses SQL that would silently mean something else than in
  Trino, as far as it is known. These differences are not refused:
  - DuckDB: dividing a DECIMAL and `avg()` of one give a DOUBLE, in Trino a DECIMAL with few digits. A DECIMAL
    divided by 0 is infinite, in Trino an error. `approx_percentile` interpolates between two values. NaN is
    equal to itself and larger than all numbers, also in `max()`; in Trino it is equal to nothing.
  - [DataFusion](#datafusion): dividing a DECIMAL and `avg()` of one give another number of digits. An integer
    that overflows gives another number, in Trino an error. NaN is equal to itself, and `min()`, `max()` and
    `ORDER BY` can treat it differently. `approx_percentile` fails.

### DataFusion

```yaml
# uv run ldbench run compare.yaml
benchmark: tpch
scale_factor: 1
resources: {memory: 10g, cpus: 4}
targets:
  - {name: trino, source: "484"}
  - {name: datafusion, engine: datafusion, source: "56.0.0"}    # an exact release, or latest
```

Apache DataFusion comes as its Python package, from release 56.0.0 on, on this machine or
[on a server of its own](#duckdb-and-datafusion-on-a-server-of-their-own). ldbench needs PyIceberg to find the files of
a table: `uv sync --extra datafusion`. It installs each version once below
`$LDBENCH_HOME/datafusion`, together with PyArrow, and records versions and hashes in the results. `config` takes the
settings listed in `engines/datafusion/__init__.py` (`SETTINGS`), with their full names
(`datafusion.execution.batch_size`). [What to know](#trino-and-duckdb-in-one-run) about one node, wall time, limits,
restarts and load tests with DuckDB is true for DataFusion too. The differences:

- **It reads the Parquet files of the Iceberg snapshot directly and does not use Iceberg metadata to skip files.** The
  report says so for every run. Before the start ldbench asks the catalog for the files of all tables of the run; the
  time is `table_resolution_ms` in the result and not part of any query. DataFusion lists the directory of a table and
  skips files and row groups by the statistics in the Parquet files. So with a partitioned layout it opens the footer
  of every file, where an engine that reads Iceberg skips whole partitions first.
- **Tables it cannot read are refused before the run**: with delete files, with files outside of the data
  directory or without the ending `.parquet`, or with other files in that directory than the current snapshot
  has. ldbench also reads the footer of every file: its columns must be those of the table, with the same
  field IDs, names, types and order. So a table whose schema was changed after files were written is refused.
  When a table or a file in its directory changes during the run, the results of DataFusion count as failed,
  and levels of a load test as disturbed.
- **NaN.** `max()` of a DOUBLE column with NaN can come from the statistics in the Parquet files, which leave
  NaN out.
- **Queries of the catalog.** The queries i01 to i06 of logistics ask the catalog for its tables and columns.
  DataFusion would only list what ldbench registered, so they count as not supported.
- **Memory.** 80% of `memory` is a pool that the running queries share; sorts and aggregations that need more spill to
  disk. Hash joins do not spill. A query that finds no memory in the pool fails, next to other sessions as `rejected`.
  Some joins do not count what they need in the pool. When the process needs more than `memory`, it ends, and the
  query fails. At scale factor 1 that happens to j30 of logistics (29 joins) with 7 GB; with
  `config: {datafusion.optimizer.prefer_hash_join: false}` it needs about a second.
- **Cancel.** DataFusion stops a query at the next batch. Some joins do not get there. When the process still works one
  second after a cancel, or another session runs a query, ldbench ends the process and starts a new one. The queries of
  other sessions then fail as `engine_restarted`. So a query that reaches its time limit in a load test usually
  disturbs its level.
- **Threads.** A query uses `cpus` partitions. The process has two threads per CPU, bound to `cpus` CPUs, because a join
  that keeps its thread would block the queries of all other sessions.
- **Caches.** DataFusion keeps no file data in memory, only the footers of the files, so it reads from the storage in
  every execution. To compare, turn off the caches of the others as shown above.
- **Statistics.** Bytes read are the parts of the files that the scans ask for. Trino reads small files as a whole, so
  with a partitioned layout it can have several times as many. Spilled bytes are what the operators report. Planning
  time ends when the physical plan is there. There is no CPU time as Trino defines it; `process_cpu_ms` in
  `result.json` is that of the process.

### DuckDB and DataFusion on a server of their own

On a [command cluster](#servers-that-your-own-scripts-start) both run on the server that your scripts deploy, next to
Trino or alone. One deployment then serves all three, with a `restart` from one engine to the next:

```yaml
# uv run ldbench run three-engines.yaml
benchmark: tpch
scale_factor: 100
resources: {memory: 48g}
cluster:
  type: command
  workers: 0                      # both run on one server and refuse workers
  deploy: ./deploy.sh
  restart: ./restart.sh
  teardown: ./teardown.sh
targets:
  - {name: trino, source: "484"}
  - {name: duckdb, engine: duckdb, source: "2.0.1"}
  - {name: datafusion, engine: datafusion, source: "56.0.0"}
```

For these engines `LDBENCH_IMAGE` is empty, and `LDBENCH_PYTHON` is the version of Python that the server needs, for
example `3.13`. `$LDBENCH_CONFIG_DIR/service` has all that the script copies to the server: a small service that needs
only Python. The script ends the engine that ran before, starts the service on an address of the private network, and
writes `http://<address>:<port>` to `$LDBENCH_CONFIG_DIR/coordinator-url`. As one more `case` of the script above:

```bash
    duckdb | datafusion)
      tar -C "$LDBENCH_CONFIG_DIR" -c service | ssh "$1" "umask 077 && tar -x -C engine-config"
      ssh "$1" "mkdir -p engine-data && docker run -d --name engine --network host --user \$(id -u) \
        -v \$PWD/engine-config/service:/service:ro -v \$PWD/engine-data:/data python:$LDBENCH_PYTHON-slim \
        python3 -I -S /service/_service.py $PRIVATE_ADDRESS 8080 /data"
      echo "http://$PRIVATE_ADDRESS:8080" >"$LDBENCH_CONFIG_DIR/coordinator-url" ;;
```

[`deploy/aws-ec2-k3s/`](../deploy/aws-ec2-k3s/README.md) does the same with a pod. It has not been run on AWS yet.

- **The engine's packages** are installed on ldbench's machine as for a local run, with the same recorded hashes.
  ldbench sends them to the service, which uses them only when they have the SHA-256 that came with the scripts. The
  server downloads nothing. It needs Linux, the same version of Python, the same kind of CPU and a glibc that is new
  enough; ldbench refuses another one before the first measurement.
- **Limits.** `resources` are checked against the server, not against ldbench's machine. The service binds the engine to
  that many whole CPUs and ends it when it uses more than `memory`, as in a local run. Spill files go to the directory
  in the last argument of the service. Give its container about 2 GB more than `resources.memory`, and no CPU limit.
- **Wall time** is measured by ldbench from sending the statement until the last row is read, as for Trino. All rows
  cross the network, also in measured runs, which only count them: DuckDB 1.5 and DataFusion send counted rows as Arrow
  data, while DuckDB 2.x sends the first 2,000 rows as JSON (to keep its profiling statistics) and streams any further
  rows as Arrow; Trino sends JSON. At most about 16 MB per statement are on the way, so a slow client or network slows
  the statement down but needs no memory. The times in a [query profile](query-profile.md) and `process_cpu_ms` are
  measured on the server, and the second one includes preparing the rows for the network.
- **Do not mix the two ways.** The result has `client: network`, and with the `cluster` of the run the machine class is
  another one. When one run has both, the report says that their times do not compare, and `ldbench gate` does not
  compare their wall time.
- **Who can use the service.** Each start has a random token of 32 bytes in `service/service.json`. Both sides prove that
  they know it (HMAC-SHA256 over random numbers of this one connection); it is never sent over this connection. Who
  does not know it gets no answer and is disconnected after 5 seconds at the latest. The service of the configuration
  before has another token, so it cannot be measured by mistake. When ldbench's connection ends, the engine ends.
- **The network has to be private.** The connection is not encrypted: who sees the traffic can read SQL, rows and, with
  a key pair, the storage's secret key, and who can change it can change the results or send statements. Let only
  ldbench's machine reach the port. The service refuses `0.0.0.0` unless the last argument is `--every-address`, for a
  container with a network of its own.
- **Keys of the storage.** With a key pair, ldbench sends it after the handshake, and the service keeps it in memory
  only. With `LDBENCH_S3_ENGINE_CREDENTIALS=chain` the service itself gets the temporary keys of the server's role
  (IMDSv2) or of its container (ECS, EKS Pod Identity). They never reach ldbench. A local run still needs a key pair.
- **Runs that are longer than the life of those keys** work: the engine gets new keys before the old ones expire, in all
  sessions. **A statement that runs at that moment does not get them.** DuckDB and DataFusion end it with the keys it
  started with, and it fails with `ExpiredToken` when it outlives them. AWS has new keys at least five minutes before
  that and the service looks once a minute, so statements of up to about four minutes are safe. A longer one fails when
  it runs while its keys expire. Use a key pair when queries take longer. This was tested with stand-ins for AWS, not
  on AWS.

**What the network costs.** A short result costs one round trip. A large one costs what it takes to send it: all 16 columns
of `lineitem` at scale factor 1 (6 million rows) are 1.0 GB as Arrow data, 169 bytes per row, for both engines, and its
first column alone is 48 MB. Over 10 Gbit/s the 1.0 GB takes at least 0.8 seconds, whatever the engine does. Most queries of
the benchmarks return few rows, so look at the number of rows before you compare a query that returns many.

## Private benchmark packages

To run your own private queries with ldbench and publish them to your private site without changing this repository,
put the benchmark directory in a Python package and announce it under the `ldbench.benchmarks` entry-point group:

```toml
[project.entry-points."ldbench.benchmarks"]
mydashboards = "my_package.ldbench_benchmarks:BENCHMARK_DIR"
```

`BENCHMARK_DIR` is a `pathlib.Path` (or string, or zero-argument callable returning one) pointing to a directory with
the same layout as `src/ldbench/benchmarks/<name>/`:

- `benchmark.yaml` (`name` must match the entry-point name)
- `queries/any/<id>.sql` (or `queries/sf<N>/<id>.sql`)
- optional `descriptions.yaml`, `schema.yaml`, `overrides/<engine>/`

### Reusing an existing dataset

If your queries read the tables of a built-in benchmark (for example SSB or TPC-H), set `dataset:` in `benchmark.yaml`:

```yaml
name: mydashboards
title: My SSB Dashboards
dataset: ssb
disclaimer: "Private dashboard queries on SSB tables."
queries: [d01, d02]
```

Setting `dataset: ssb` inherits `tables`, `scale_factors`, `layouts`, `default_layout`, `generator` and `schema.yaml`
from `ssb`. `ldbench run`, `ldbench load`, `ldbench dataset build` and `ldbench check-sql` reuse the existing `ssb`
Iceberg schema and dataset manifest without generating or loading anything twice.

### Checking, running and publishing

```bash
uv pip install ./my-benchmarks
uv run ldbench benchmarks list
uv run ldbench check-sql -b mydashboards -t 484
uv run ldbench compare latest --engine duckdb -b mydashboards --sf 1 --warmup 0 -n 1
uv run ldbench load 484 -b mydashboards --sf 1 --users 1,4 --duration 30s
uv run ldbench publish-private-site results/<run_id> --results-repo <private-repo-or-dir>
```

- **Isolation and failures:** a plugin cannot take the name of a built-in benchmark. A broken plugin (import error,
  invalid YAML, unknown or cyclic `dataset:`) is shown with its error in `ldbench benchmarks list` and does not stop
  other benchmarks from working.
- **Never public or from requests:** hosted requests (`request.py`), `ldbench gate --confirm`, `ldbench publish`
  (public results branch) and `scripts/make_docs.py` allow built-in benchmarks only.
- **Site builds without the package installed:** runs of a plugin benchmark record their title, disclaimer, table names,
  query descriptions and tags in `result.json`, so reports and `ldbench publish-private-site` / `ldbench data build`
  show them even on a machine where the plugin package is not installed.

See [`tests/plugins/acme-benchmarks/`](../tests/plugins/acme-benchmarks/) for a complete working example.

## Preparing engines and running without downloads

On servers without internet access, or when every downloaded artifact must be reviewed first, prepare a run config in a separate step and then run with `--offline` (or `LDBENCH_OFFLINE=1`).

### 1. Inspect what a run needs (`--list`)

```bash
uv run ldbench prepare run.yaml --list
```

`--list` prints every package, DuckDB extension, container image and benchmark generator tool (`tpcgen-cli`) that `run.yaml` requires — with its version, size and source URL or image reference — without downloading or building anything. Shared packages (such as `pyarrow`, needed by both DuckDB and DataFusion) appear once with every engine that uses them.

### 2. Download, verify and build ahead of time

```bash
uv run ldbench prepare run.yaml
```

This downloads Python wheels and DuckDB extensions into the shared cache under `$LDBENCH_HOME/cache/packages/` (so `pyarrow` is downloaded once and reused by both DuckDB and DataFusion), checks SHA-256 hashes, builds the engine environments under `$LDBENCH_HOME/<engine>/`, pulls the required container images (Trino, stack, OPA and storage proxy if configured), and prepares any PyPI dataset generator tool (`tpcgen-cli`) under `$LDBENCH_HOME/tools/`. Pass `--no-tools` when the dataset is already built.

### 3. Install from a local folder (`--from-dir`)

When packages and DuckDB extensions have been approved and placed in a local folder:

```bash
uv run ldbench prepare run.yaml --from-dir /path/to/packages --offline
```

`--from-dir` reads wheels (`.whl`) and DuckDB extensions (`.duckdb_extension.gz` or `.duckdb_extension`) strictly from that folder without contacting PyPI or the internet, copies them into the shared cache with recorded SHA-256 hashes, and builds the engine environments. A missing package or extension stops immediately and names what is missing.

### 4. Run without downloads (`--offline` / `LDBENCH_OFFLINE=1`)

```bash
uv run ldbench run run.yaml --offline
uv run ldbench compare 484 2.0.1 --offline ...
uv run ldbench load 484 -b tpch --users 1,4 --duration 1m --offline
```

Setting `--offline` or `LDBENCH_OFFLINE=1` forbids all downloads (PyPI, DuckDB extensions, `tpcgen-cli`, Trino release tag lookups, GitHub/git fetches, and Docker/process-runtime image pulls). Before the first engine starts, ldbench checks that every required image, engine build, extension, installed file (against its `RECORD` SHA-256 hashes) and cached wheel is present and unchanged. If anything is missing or has a changed hash, the command stops immediately and names the missing or changed file or image.

Offline runs require exact versions (such as `484`, `2.0.1`, `56.0.0`), not `latest` or pull-request specs. Only network traffic to the storage stack and the run's own servers is allowed.
