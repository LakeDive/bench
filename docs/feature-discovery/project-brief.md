# Project brief: LakeDive Bench (`ldbench`)

Research snapshot, 10 December 2026. Repository `LakeDive/bench`, 69 commits from 26 Nov to 4 Dec 2026.

## Goal

Stated in `docs/research-and-plan.md` line 3: an open-source, engine-agnostic benchmark harness that runs standard analytical benchmarks against query engines and table formats, tracks results across releases and pull requests, compares engines, collects more than wall time (bytes read, files read, pruning, CPU, memory) and publishes a readable report. Trino with its Iceberg connector is the first target; the core should not be Trino-specific.

The organisation's mission is stated in `GOVERNANCE.md`: measure and speed up analytical engine performance, upstream-first, never a competing fork. The landing page (`web/landing/index.html`) says the same: see the real resource impact of a change before it is merged.

Success criteria. **Stated:** every result is checked for correctness ("a fast wrong answer is a failure"). A change counts when its 95% interval excludes "no change" and the effect is at least 5% (`AGENTS.md`). The path to sponsored hardware runs through "a few weeks of published release and PR results" and asking the Trino maintainers whether they want PR benchmarks (`docs/funding.md`). **Inferred:** benchmarks from this service become a normal part of reviewing Trino performance PRs upstream, and that adoption is what attracts hardware sponsors.

## Target users

| user | evidence |
|---|---|
| Trino contributors testing a performance change against its merge base | issue forms `benchmark.yml`, `jmh.yml`; `CONTRIBUTING.md`; Community page |
| Maintainers of this project (approve, publish, sweeps, release watch) | README "Automation"; labels `benchmark: approved` / `publish` |
| Trino upstream maintainers, as reviewers who must trust the numbers | `docs/funding.md` step 3 |
| On-prem operators with their own Trino clusters (GitLab, air-gapped, workload replay) | `docs/onprem-airgapped.md`, `gitlab_bot.py`, Helm chart |
| AI coding agents through MCP | `mcp/`, `AGENTS.md`, Docs page MCP tab |
| Sponsors and hardware vendors | `docs/funding.md` |

**Observed usage (confirmed):** all 45 GitHub issues and PRs were opened by one person, the author. Issues #12-#44 are 33 benchmark requests filed on 4-5 Dec that screen the author's own Trino optimisations (OPA batching, shared plan fragments, hash joins, Parquet decoding). Most use the `quick` preset on 2-4 queries on the free `gh-standard` runner. The `results` branch holds 25 published and 27 unlisted runs. No other users are visible.

## Features today

All of these exist and work, unless a note says otherwise.

- **Benchmarks:** TPC-H (22 queries), TPC-DS (99), ClickBench (43), plus two of the project's own: `hierarchy` (20: recursive CTEs, 15-22 joins) and `logistics` (34: OPA row filters and column masks, 1,000-column table). Query tags (`window`, `point-lookup`...), `quick` subsets, regex query filters.
- **Targets:** any Trino release, image, tarball, fork branch, commit, `pr:N` and `pr-base:N`. Source builds use mvnd and are cached per full commit in GHCR. Short SHAs are not expanded: they skip the cache and can fail to fetch (`engines/trino/target.py` `_commit_of`; issue #41).
- **Datasets:** generated with tpcgen-cli and written once to Iceberg by a pinned Trino, then cached. Layouts: unpartitioned, partitioned, sorted, bloom filters. Optional "loaders" let each target write its own copy.
- **Measurement:** one fresh cluster per target × variant × layout, warmups, alternating rounds. Metrics come from Trino query info: wall, CPU, scheduled, planning, input bytes/rows, peak memory, spill, Iceberg scan metrics (files, manifests skipped, bytes from storage or cache), the plan and its hash, dynamic filters, and OPA request counts.
- **Statistics:** ratio of medians with a 2,000-sample bootstrap 95% interval (needs ≥3 runs). Flags significant ≥5% changes in wall and CPU time, and ≥10% changes in input bytes. Totals use a geomean.
- **Validation:** checked against official answers only for TPC-H and TPC-DS at SF1. At SF10+ and for ClickBench, hierarchy and logistics the only check is whether result fingerprints agree across configurations (issues #16, #22, #27, #39, #44 show `validated = 0`).
- **Variants and access control:** reviewed settings sets (dynamic filtering, resource groups, OPA vs batched OPA).
- **Feature manifest:** lists the commits each target adds over the baseline.
- **Profile mode:** async-profiler CPU and allocation flame graphs, operator summaries, JMX deltas.
- **JMH:** compares Trino's micro-benchmarks between two builds.
- **Load tests and replay** (added 4 Dec): concurrent users with seeded query mixes, and replay of a Trino audit-table window. Telemetry sampling, resource-group views, cluster profiles. No hosted profile can replay yet. Impersonation on clusters with authentication is unverified.
- **Request flow:** a GitHub issue form → bot validation comment → free-runner requests start automatically (at most 3 open per person, untrusted: read-only token, no secrets) → `colab-highmem` needs a maintainer label → results are posted to the issue → only a maintainer label publishes, otherwise the run is unlisted with a share link. There is a GitLab bot for on-prem, with fewer safeguards.
- **Automation:** `release-watch` runs TPC-H and TPC-DS SF1 daily against each new release (publishes only, no alert). Also `sweep` (every Nth release), `by-tag`, `jmh`, `unpublish`, and CI (lint, `check-sql` of every query on the latest Trino).
- **Site** (React, Cloudflare Pages): Releases trend, Community PR ranking, Runs, Run detail with plan diff and profiling, Compare, Explore, Query timeline, Benchmarks catalog, Request form (builds a prefilled issue URL), My runs (GitHub/GitLab SSO), Docs. Exports to CSV and Markdown. The site loads static JSON and every list page fetches all of `runs.json`. There are no notifications, feeds or badges.
- **MCP server** (Cloudflare Worker, Node adapter for on-prem): 16 tools that read catalogs, runs, comparisons, plan diffs and profiling, and open benchmark or JMH issues under the user's SSO identity. Agents cannot approve or publish.
- **On-prem:** an offline runner image, `init-onprem`, external-cluster profiles, and a Helm chart for the site and MCP. Open PR #45 adds a Kubernetes cluster type.

## Architecture

Python ≥3.11 CLI (click, numpy, pyarrow, sqlglot, the trino client). Docker runs Trino, SeaweedFS (S3) and an Iceberg REST catalog fixture. Colab runs everything as plain processes from unpacked images. The data model is `result.json` per run: run metadata, machine fingerprint, settings, manifest, configurations, and per query × configuration the executions, a summary per metric, validation, plan and result fingerprint. Optional `profile`, `telemetry` and `load` sections. Runs are stored on the git `results` branch (`runs/<id>`, `unlisted/<id>`). `site.py` turns them into static JSON indexes, including release series grouped by machine fingerprint, benchmark, scale factor and layout. The engine plugin interface is `engines/base.py`, but only Trino is implemented and many core modules import Trino code directly. Tests: two files (manifest, process runtime); stats, validation, reports, runner and target resolution have no tests.

## Constraints

- Free GitHub runners (4 vCPU, 16 GB, 6 h jobs) are shared. The project's own docs say wall-time differences under about 10% are mostly noise. Issue comments show at least 6 different CPU models on `gh-standard`, and Colab changed CPU between sweep runs. Only comparisons within one run are reliable.
- Dedicated profiles (`large-vm`, `oci-a1-arm`, `k8s-4-workers`) are `planned`, with no runners ("waiting for a sponsor"). SF100+ cannot run on any available profile.
- Iceberg only, Trino only. TPC fair use applies: results are "derived" and not comparable to published TPC results.
- Requests may only choose reviewed profiles, presets and variants. Code from requests runs as untrusted. Publishing is opt-in by a maintainer.
- Cloudflare Pages has a 25 MiB file limit, so the site uses compact `result.json` files. The GitHub Actions cache is 10 GB.

## Known gaps

1. No regression alerting or change-point detection across runs. `release-watch` publishes silently.
2. Validation is weak beyond SF1 TPC-H/TPC-DS (fingerprint agreement only).
3. Only one engine, so the cross-engine goal is unmet (DuckDB/Spark + SQLGlot was planned as Phase 4). There is no S3 request logging and no use of the Iceberg ScanReport API.
4. No dedicated hardware, so there is no stable long-term trend line.
5. Request friction: no short-SHA expansion; a failure comment gives no reason; hitting the 3-request cap means editing the issue later (#26 was never run and #27 duplicated it); quick screens often need a second confirming request (#38 → #39).
6. Docs contradict each other. `getting-started.md` says every run needs maintainer approval, but the README auto-approves free runners. `GOVERNANCE.md` says `publish: true`, while every other doc uses the label. The Docs page claims Delta/Hive/Hudi support on-prem; the README says Iceberg only.
7. `release-watch` and `by-tag` call `benchmark.yml` without `secrets: inherit`, so their site deploys are probably skipped (inferred). On GitLab, a failed approved issue may re-run on every poll (inferred).
8. Every list page loads all of `runs.json`, with no paging on the server side.
9. No users beyond the author yet. Nothing posts to `trinodb/trino` PRs.
