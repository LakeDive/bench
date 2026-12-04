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

## 2. It starts, or a maintainer approves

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
and closes the issue. A failed run leaves the issue open (label `benchmark: failed`); fix the
request and re-approve it.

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

## Benchmarking access control (OPA)

Use the `logistics` benchmark (or any other one) with **Access control** `opa` or `opa-batched`, or with the
settings variants `access-control`, which run every target three times in one run: without access control, with
OPA (one request per check) and with batched OPA. ldbench starts an OPA server next to Trino with the
benchmark's policy; the policy answers immediately, so the run measures what Trino does with the answers. Each query also records how many policy queries it sent
to OPA (`opa_requests`, read from OPA's `/metrics` before and after the execution; a metric in the report and a
table in `summary.md`), which shows whether a change saves round trips even when wall time does not move.

| logistics queries | what they measure | access control |
|---|---|---|
| `i01`-`i06` | metadata discovery (`information_schema`, `SHOW`) over 1,032 tables and 22,000 columns | with and without |
| `w01`-`w03` | the 1,000-column table and a query over 140 empty tables | with and without |
| `j01`, `j05`, `j15`, `j30`, `m05` | 1 to 30 operational tables, as the harness user (no filters) | with and without |
| `j*_simple` | row filter on a column of the table (`status = 'ACTIVE'`) | needed |
| `j*_exists`, `j*_in` | row filter with an `EXISTS` / `IN` sub-query on `access_manifest`, on every table | needed |
| `j05_*_narrow`, `j05_*_wide` | the same at 0.3% and 78% selectivity (17% otherwise) | needed |
| `j05_mask`, `m05_mask`, `*_mask_exists` | column masks (NULL, SHA-256, redaction), alone and with a row filter | needed |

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

## Exploring results

- **Runs**: every published run; filter by benchmark, profile and kind, sort by change,
  improvements, regressions or total time.
- **Explore queries**: every query of every comparison; find the biggest improvements and
  regressions, filter by plan changes, and see the distribution of changes.
- `data/runs.json` and `data/queries.json` on the site hold the same data for your own analysis.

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

To add a profile, open a pull request with a new file; maintainers review it. Settings
variants (`src/ldbench/profiles/variants/`) and repetition presets
(`src/ldbench/profiles/presets.yaml`) work the same way. CI checks that the workflow form
and the issue form list exactly the available choices (`ldbench profiles check`).

The machine class shown in reports includes the profile, so results from different profiles
are never compared or charted together. See [funding.md](funding.md) for getting the planned
hardware.

### How the planned profiles work

- `large-vm` / `oci-a1-arm`: a VM registered as a self-hosted runner with the profile's label.
  Same code path as GitHub runners.
- `k8s-4-workers`: a runner inside the cluster deploys each build with the official Trino Helm
  chart (`deploy/kubernetes/deploy.sh`), using the catalog files rendered for that version,
  and tears it down afterwards. Data lives in S3 with an Iceberg REST catalog
  (`LDBENCH_STACK=external`). Not exercised yet.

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
uv run ldbench dataset build -b tpch --sf 1
uv run ldbench queries -b tpcds -m 'avg\s*\('          # list a selection
uv run ldbench compare 483 484 -q q01,q06 -n 2         # any targets, any options
```
