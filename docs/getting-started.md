# Getting Started with LakeDive Bench (`bench.lakedive.org`)

LakeDive Bench measures **wall time, CPU time, peak memory, spill, Iceberg pruning, storage I/O, query plans, and official answer correctness** on shared Apache Iceberg tables.

```mermaid
flowchart LR
  User["Contributor / AI Agent\n(GitHub Issue or MCP)"] --> Parse["Bot Validates Request\n(targets, profile, queries)"]
  Parse -- "gh-standard, gh-distributed:\nstarts automatically" --> Run["Runner executes benchmark\n(GitHub Runner / Colab)"]
  Parse -- "colab-highmem" --> Approve["Maintainer adds\nbenchmark: approved"]
  Approve --> Run
  Run --> Issue["Summary posted to Issue\n+ raw results artifact"]
  Run -. "Only if maintainer also\nadds benchmark: publish" .-> Site["results branch (JSON)\n-> bench.lakedive.org"]
```

---

## 1. Request a Benchmark (Zero Local Setup)

1. Open **[New Benchmark Request](https://github.com/LakeDive/bench/issues/new?template=benchmark.yml)**.
2. Fill in **What are you testing?** (required — shown in reports and on the site if published), **Baseline**, **Change**, **Benchmark**, **Scale factor**, and **Cluster profile**.
3. The bot validates your request and comments what will run.
4. On the free GitHub runner profiles (`gh-standard`, `gh-distributed`) the run **starts automatically**, a few per person at a time. Only `colab-highmem` waits until a maintainer adds **`benchmark: approved`**.
   - Results are **always** posted back to the issue with a full Markdown summary and downloadable artifact.
   - Results are **only** published to **`https://bench.lakedive.org`** if a maintainer also adds **`benchmark: publish`**.
   - Maintainers can remove any published run anytime via **Actions → `unpublish`**.

### Using an AI Agent (MCP with GitHub SSO)
Connect Claude, Codex, Antigravity, or Cursor to `https://bench.lakedive.org/mcp` (see [mcp/README.md](../mcp/README.md)). It authenticates via GitHub OAuth (SSO) so issues are opened under your own GitHub account.

---

## 2. Options Reference

| Option | Accepted Values | Notes |
|---|---|---|
| **Targets (`baseline`, `change`)** | `484`, `latest`, `pr:N`, `pr-base:N`, `github:owner/repo@branch`, `image:registry/repo:tag` | Always compare a PR against `pr-base:N` (its merge base), not an unrelated release. Custom private registry images (`image:host:port/repo:tag`) work directly with no build. |
| **Benchmarks** | `tpch` (22q), `tpcds` (99q), `clickbench` (43q), `hierarchy`, `logistics` | Standard TPC-H/TPC-DS/ClickBench plus LakeDive's recursive/many-join (`hierarchy`) and OPA authorization (`logistics`) suites. |
| **Scale Factor** | `1`, `10`, `100` (depends on cluster profile) | Use SF1 for fast feedback. SF10 runs on `gh-standard` and `colab-highmem` (`hierarchy`: SF1 only), SF100 needs a dedicated cluster. |
| **Cluster Profiles** | `gh-standard`, `gh-distributed`, `colab-highmem`, or custom `external` profiles | Reviewed profiles live in `src/ldbench/profiles/clusters/`. |
| **Repetitions (`preset`)** | `quick` (1w/3r, 1 round), `standard` (1w/5r, 2 rounds), `thorough` (2w/5r, 4 rounds) | Use `quick` while iterating; `standard` or `thorough` before publishing. |
| **Queries / Filter** | `all`, `quick`, `tag:window`, `q01,q06`, or SQL regex `-m 'avg\s*\('` | Run only the queries affected by your change for fast feedback. |
| **Variants** | `defaults`, `access-control`, `dynamic-filtering`, `large-dynamic-filters` | Compare Trino config/session settings side-by-side in one run. |
| **Access Control** | `defaults` (none), `opa`, `opa-batched` | Tests Open Policy Agent authorization overhead & row-filter/mask queries. |

---

## 3. Running Locally via CLI

Requirements: Docker and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run ldbench stack up                              # SeaweedFS (S3) + Iceberg REST catalog
uv run ldbench dataset build -b tpch --sf 1          # generate + load once
uv run ldbench compare 483 484 -b tpch -q quick -n 3 # compare two releases locally
```
*(Both `lakedive-bench` and the short alias `ldbench` work identically.)*

Results are written locally to `results/<run_id>/{result.json,summary.md,report.html}`.

---

## 4. Reading `bench.lakedive.org`

- **Official Releases (`/`):** Multi-version Trino trend charts (Wall Time, CPU, Input Bytes, Peak Memory) across benchmarks.
- **Community PRs (`/community`):** PRs & branches automatically ranked with **linked upstream PR + passing upstream tests + verified answers + strong gains first**.
- **Side-by-Side (`/compare`):** Compare any two published runs or versions side-by-side with machine-class compatibility checks and shareable URLs.
- **JSON API (`/data/index.json`):** Pure JSON endpoints (`releases.json`, `community.json`, `runs.json`, `queries.json`, `runs/<id>/result.json`) with CORS enabled for scripts and notebooks.
