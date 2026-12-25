# Request a benchmark

Benchmark a Trino change on [bench.lakedive.org](https://bench.lakedive.org) with nothing to install. You open a
GitHub issue, a bot runs the benchmark on shared runners, and the results come back to the issue.

LakeDive Bench measures wall time, CPU time, peak memory, spill, Iceberg pruning, storage I/O and query plans on
shared Apache Iceberg tables, and checks every answer against the official one.

## 1. Open a request

1. Open a [new benchmark request](https://github.com/LakeDive/bench/issues/new?template=benchmark.yml).
2. Fill in **What are you testing?** (shown in the report and on the site), **Baseline**, **Change**,
   **Benchmark**, **Scale factor** and **Cluster profile**.
3. The bot checks the request and comments what will run.

An AI agent can open the same request for you: [AI agents](ai-agents.md).

## 2. It runs

- On the free GitHub runner profiles (`gh-standard`, `gh-distributed`) the run starts by itself, a few per person
  at a time.
- `colab-highmem` waits until a maintainer adds the label `benchmark: approved`.

## 3. Read the results

- The bot posts a summary to the issue, with a link to the full report and the raw files.
- A maintainer can add `benchmark: publish` to list the run on bench.lakedive.org. Runs that are not published
  stay reachable only through the issue's link.

## Options

| option | values | tip |
|---|---|---|
| **Baseline, Change** | `484`, `latest`, `pr:N`, `pr-base:N`, `github:owner/repo@branch`, `image:registry/repo:tag` | compare a pull request with `pr-base:N`, its merge base; images need no build |
| **Benchmark** | `tpch` (22 queries), `tpcds` (99), `clickbench` (43), `ssb` (13), `hierarchy`, `logistics` | details in [benchmarks](benchmarks.md) |
| **Scale factor** | `1`, `10`, `100`, by profile | SF1 for fast feedback |
| **Cluster profile** | `gh-standard`, `gh-distributed`, `colab-highmem` | reviewed files in `src/ldbench/profiles/clusters/` |
| **Preset** | `quick`, `standard`, `thorough` | `quick` while you iterate, `standard` or more before publishing |
| **Queries** | `all`, `quick`, `tag:window`, `q01,q06` | run only the queries your change touches |
| **Variants** | `defaults`, `access-control`, `dynamic-filtering`, `large-dynamic-filters` | Trino settings compared side by side in one run |
| **Access control** | `defaults`, `opa`, `opa-batched` | cost of Open Policy Agent checks, row filters and masks |

Every option, profiling, load tests and replay: [how to benchmark a change](how-to.md).

## Run it on your own machine

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/LakeDive/bench.git && cd bench
uv sync
uv run ldbench stack up                              # SeaweedFS (S3) and an Iceberg REST catalog
uv run ldbench dataset build -b tpch --sf 1          # generate and load the tables once
uv run ldbench compare 483 484 -b tpch -q quick -n 3 # compare Trino releases 483 and 484
```

Results are written to `results/<run_id>/` (`result.json`, `summary.md`, `report.html`).

## The site

- **Releases** (`/`): trends across the releases of an engine for every benchmark.
- **Community** (`/community`): pull requests and branches, ranked.
- **Compare** (`/compare`): any two published runs side by side.
- **JSON** (`/data/index.json`): the same data for scripts and notebooks.
