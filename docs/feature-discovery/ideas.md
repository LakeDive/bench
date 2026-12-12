# Feature ideas

Five research subagents each proposed 4-6 ideas from one angle: user pain, competitors, untapped assets, growth and bold bets. That gave 26 ideas. Ideas that covered the same ground were merged, and ideas that already exist were dropped. The 12 below are rewritten in one style. The angle each idea came from is left out on purpose, because the scorers did not see it either.

Evidence is either a file path in `LakeDive/bench`, an issue number in that repository, or an external link. Assumptions are labelled.

---

## I1. Regression alerts on the release series

**What it does.** After `release-watch` or `sweep` publishes, a change-point check (for example E-Divisive, as in Nyrkiö, or a history-based threshold as in Bencher) runs over each release series in `data/releases.json` and `data/query-history/`, per query and metric (wall, CPU, input bytes, plan hash). When it finds a step change, it opens or updates one GitHub issue per release. The issue names the queries, the metric, the releases on each side and a link to the Compare page.

**Who it helps.** Project maintainers and Trino maintainers. Today `release-watch` publishes a new release run and tells nobody. A regression is only noticed if someone opens the Releases page.

**How it advances the goal.** The goal includes tracking results across releases. Alerts turn the stored series into findings someone acts on.

**Evidence.** `.github/workflows/release-watch.yml` only publishes, although it already has `issues: write`. `site.py` `_series` and `_write_query_histories` already build per-query release series with `plan_hash`. Today the only regression flag is a UI list of the 4 biggest jumps (`ReleasesPage.tsx`). External: [Nyrkiö change-detection](https://github.com/nyrkio/change-detection), [Bencher thresholds](https://bencher.dev/docs/explanation/thresholds/), [conbench benchalerts](https://github.com/conbench/benchalerts). Assumption: release series grouped by machine fingerprint are long enough, even though `gh-standard` changes CPU between runs.

## I2. Automatic bisection of a release regression

**What it does.** When a release-to-release change is flagged (by I1 or by hand), a workflow lists the commits between the two releases and binary-searches them with source builds. It runs only the affected queries, and all candidates run in one job on one machine. It posts the first commit where the change appears, with its plan diff, to the alert issue.

**Who it helps.** Trino maintainers. A report that "release N is slower" otherwise leaves hundreds of commits to search by hand.

**How it advances the goal.** It gives a concrete, attributable upstream finding. This is the kind of result that makes Trino maintainers value the service (`docs/funding.md` step 3). Comparing inside one run avoids the cross-run noise problem.

**Evidence.** `manifest.py` already lists commits between targets (`_compare_api`, `_compare_git`). Source builds are cached per full commit in GHCR (`engines/trino/target.py` `_cache_ref`). A run can hold several targets. External: Chromium's perf sheriffing starts bisections automatically ([example](https://issues.chromium.org/issues/484577138)). Assumption: about 7-10 source builds plus short runs fit within the 6 h runner limit and the 10 GB cache.

## I3. Benchmarking Trino pull requests from the PR itself

**What it does.** First version: a scheduled job finds open `trinodb/trino` PRs that look performance-related (title or release-note line "Improve performance of..."). It runs `pr:N` against `pr-base:N` with the `quick` preset on a free runner, publishes an unlisted run, and offers a "copy for PR" Markdown block. The bot posts nothing upstream. Later version, with Trino maintainers' consent: a GitHub App reacts to a comment such as `/ldbench tpcds quick` from allow-listed users and posts the verdict on the PR.

**Who it helps.** Trino contributors, who today paste hand-run numbers into PR descriptions, and Trino reviewers, who have no common report format.

**How it advances the goal.** The stated goal is to track results "across releases and pull requests". The inferred success criterion is adoption in upstream PR review. `docs/research-and-plan.md` §6 already plans PR automation.

**Evidence.** The `pr:N` and `pr-base:N` targets exist (`engines/trino/target.py` `resolve`). Brief gap 9: nothing posts to `trinodb/trino`. All requests so far come from one user. External: rustc-perf's PR comment flow ([rustc-dev-guide](https://rustc-dev-guide.rust-lang.org/tests/perf.html)), the DataFusion benchmark epic asking for comment triggers ([apache/datafusion#21165](https://github.com/apache/datafusion/issues/21165)), and a Trino PR with author-posted numbers ([trinodb/trino#20274](https://github.com/trinodb/trino/pull/20274)). Assumption: the "looks performance-related" filter needs tuning on real PR titles.

## I4. Requests that recover on their own

**What it does.** Three changes to the request flow:
1. A request held back by the per-person cap (3 open auto-approved requests) waits in a visible queue. It starts automatically when one of the author's runs finishes.
2. Validation expands short commit SHAs to full ones, or rejects them with a clear message.
3. When a run fails, the bot's comment names the failed step and quotes the last error lines.

**Who it helps.** Requesters and MCP agents. Today they must edit an issue to restart it, they lose hours on a bad SHA, and the failure comment only says "Benchmark failed" with a link.

**How it advances the goal.** Fewer lost or wasted runs means more PR results per runner-hour, and it removes friction for any new user.

**Evidence.** `issue-benchmark.yml` posts "Not started yet... Edit this issue after one finishes" and has no trigger for when a slot frees up. Issue #26 never ran and #27 duplicated it. `target.py` `_commit_of` passes a 7-40 character hex string through unchanged, `checkout` fetches it with `--depth 1`, and `_cache_ref` skips the cache unless the SHA is 40 characters. Issue #41 failed on a short SHA and #44 re-ran it. The failure comment is in `benchmark.yml` (report job).

## I5. Noise-aware verdicts

**What it does.** Scheduled A/A runs (the same release against itself) on each runner profile, plus the repeated baseline executions already in published runs, produce a measured noise band per query and CPU model. Requests then use these bands three ways:
- Before running, the bot warns when the preset and query count cannot detect a 5% change.
- After running, results inside the noise band are labelled "inconclusive", with a prefilled `standard` or `thorough` follow-up request.
- A public page shows the false-positive rate of the ≥5% / 95% rule per profile.

**Who it helps.** Contributors screening changes on the free runners, and reviewers deciding whether to trust a number.

**How it advances the goal.** It makes free-runner results trustworthy until dedicated hardware exists. It also replaces the docs' "roughly 10% is noise" with a measured figure that sponsors and maintainers can check.

**Evidence.** `stats.py` uses only the executions inside one run. Baseline `6842ddd2` appears in 24 published or unlisted runs and `9416c945` in 19, across 8 CPU models (`origin/results`). Issue #38 (`quick`) showed -6.9% wall time; #39 (`standard`) showed +3.0% and +1.9% for related targets on another CPU model. In 16 of 24 `quick` result comments, the bot reported no significant change. `docs/funding.md` states the noise level only roughly.

## I6. Control targets that must match the baseline

**What it does.** A request can mark a target as a control, for example "the PR with its feature flag off". The report then checks each query for equivalence with the baseline (interval inside ±5%, same plan hash, same result fingerprint). It flags control queries that differ as noise or a flag leak, and shows the control's spread next to the real change.

**Who it helps.** Authors of feature-flagged Trino PRs, and reviewers who want an in-run noise check.

**How it advances the goal.** It gives a per-run, reviewable noise estimate without dedicated hardware, which makes the reported change more credible.

**Evidence.** Issues #41, #42 and #44 describe target 3 in free text as "default off, must equal baseline". In #44 the control came out at +0.9% wall and +0.8% CPU, and the report did not judge whether that is acceptable. No control or equivalence logic exists in `request.py`, `stats.py` or `report/`.

## I7. Consensus answer ledger across runs

**What it does.** All result fingerprints, and stored result rows where present, from published runs are collected into a ledger keyed by benchmark, scale factor, query and dataset. Where earlier releases agreed on an answer, a new run that disagrees is marked as a likely wrong result. Queries whose answers vary between correct runs (for example `LIMIT` with ties) are marked nondeterministic, so they stop producing false alarms.

**Who it helps.** Contributors and reviewers at SF10+, ClickBench, `hierarchy` and `logistics`. There, the only check today is agreement inside one run, which misses a bug that all configurations share.

**How it advances the goal.** The stated principle "a fast wrong answer is a failure" becomes enforceable beyond SF1 TPC-H/TPC-DS.

**Evidence.** `validate.py` and `report.analyze` (`results_differ`) only compare within one run. Issues #16, #22, #27, #39 and #44 show `validated = 0`. In published and unlisted runs, 42 of 414 (benchmark, SF, query) keys already have more than one distinct fingerprint (`origin/results`). Assumption: some of these are nondeterministic queries, not bugs.

## I8. DuckDB as a second engine: reference answers and a first cross-engine comparison

**What it does.** A DuckDB plugin behind `engines/base.py` reads the same cached Iceberg tables. Queries are translated with SQLGlot, which is already a dependency. DuckDB first serves as the answer oracle: it computes reference answers once per dataset at any scale factor and shows a short row diff on a mismatch. Then it runs as a compared engine, with time and bytes read on the same tables.

**Who it helps.** Contributors who need validation beyond SF1. It also helps Iceberg users and vendors, who want several engines compared on the same tables (`docs/funding.md` names them as sponsors).

**How it advances the goal.** The stated goal is an engine-agnostic harness that "compares engines against each other". Today only Trino exists. Phase 4 of `docs/research-and-plan.md` plans exactly this.

**Evidence.** `engines/base.py` defines a generic protocol, but many core modules import Trino code directly (dataset, profiling, telemetry, manifest, cli). The landing page says the project is "expanding to DuckDB and Spark". External: [Arrow #45393](https://github.com/apache/arrow/issues/45393) shows row diffs helping diagnose wrong answers. Assumption: DuckDB's Iceberg extension can read the REST catalog tables or their Parquet files, with tolerance rules for decimals and floats.

## I9. Per-table read breakdown

**What it does.** The per-table input statistics that every execution already records (table, columns read, physical input bytes and rows) are shown in Run detail and Compare, in the Markdown summary and through an MCP tool. A change in input bytes is then attributed to tables, for example "store_returns +40%, others unchanged".

**Who it helps.** Contributors working on pruning, Parquet readers or OPA column masks, and agents explaining a result.

**How it advances the goal.** It delivers "more than wall time" at a finer level, from data the harness already collects.

**Evidence.** `engines/trino/__init__.py` `extract_stats` builds `inputs[]` per execution. No code in `site.py`, `report/`, `web/bench/src` or `mcp/src` reads it (grep).

## I10. Results from volunteers' stable hardware

**What it does.** An `ldbench submit` command runs a fixed release-tracking preset on the user's own dedicated machine or cluster and opens a pull request that adds the `result.json` to the `results` branch. CI checks the schema, machine fingerprint and validation status. The site shows these runs as separate "community hardware" release series.

**Who it helps.** On-prem operators, who get a reason to use the tool and be listed. The project gets stable long-term trend lines before any sponsor provides hardware.

**How it advances the goal.** It produces the release tracking on stable machines that the free runners cannot, and it brings in users beyond the author.

**Evidence.** All dedicated profiles are `planned` with no runner (`profiles/clusters/large-vm.yaml`, `oci-a1-arm.yaml`, `k8s-4-workers.yaml`). `site.py` already groups series by machine fingerprint. External: ClickBench grew to 100+ systems through community PRs ([README](https://github.com/ClickHouse/ClickBench/blob/main/README.md)) and has a hardware results page ([clickhouse.com/benchmark/hardware](https://clickhouse.com/benchmark/hardware)). Assumption: maintainers review each submission. Results can only be trusted as far as the submitter's honesty.

## I11. Verdicts from hardware-independent counters

**What it does.** Comparisons on shared runners lead with metrics that do not depend on CPU model or neighbours: CPU instructions retired per query (from perf or async-profiler event counters), input bytes and rows, files and manifests scanned, plan hash, and spill. Wall time becomes secondary, and each verdict says which signal backs it.

**Who it helps.** Everyone on the free runners. The docs say wall-time differences under about 10% are noise there, and issue comments show at least 6 CPU models on `gh-standard`.

**How it advances the goal.** It makes the "more than wall time" metrics the reliable core of a result, and reduces the dependency on dedicated hardware.

**Evidence.** `profiling.py` already drives async-profiler. Input bytes, scan metrics and plan hash are collected (`extract_stats`), and the summary already lists input-byte changes ≥10%. External: rustc-perf and CodSpeed use instruction counts for low-noise CI. Assumptions: hardware counters may not be exposed on virtualised GitHub runners, and JIT/GC effects may make JVM instruction counts noisy. Neither has been measured.

## I12. Upgrade-readiness report from a production replay

**What it does.** An on-prem operator replays a window of production queries against the current Trino and a candidate release. The output is a go/no-go report: latency per resource group, new failures, queries whose result fingerprints or plans differ, and the OPA request counts.

**Who it helps.** On-prem operators, who otherwise upgrade Trino without knowing how their real workload will behave.

**How it advances the goal.** It shows the real impact of a version change on real queries before it ships. Companies have a reason to fund that.

**Evidence.** `replay.py` already replays audit-table windows read-only, impersonates the original users and compares levels (`compare_level`). It does not record result fingerprints or plan hashes (grep). Brief: impersonation on clusters with authentication is unverified, and no hosted profile has a `replay:` section.

---

## Cut, and why

| idea (source angle) | reason |
|---|---|
| Impact by query tag (untapped assets) | Already exists: `TagBreakdown.tsx` in Compare and Run detail, and per-tag breakdown in the MCP tool `compare_configs`. |
| Summary across related requests (user pain) | Weaker than I5 and I6, which fix the cause, unreliable quick screens, rather than the bookkeeping around them. Grouping by run label could be added to My runs later. |
| Release-notes claim checker (growth) | Mapping free-text release notes to queries would start manual. Confidence and reuse are low, and it depends on I1 existing first. |
| Embeddable result cards and badges (growth) | Applies to any project. The run pages already export Markdown and copy links. Without upstream users (I3) there is nobody to embed for. |
| Comment-command bot on Trino PRs (competitors, bold bets) | Merged into I3 as its later stage. It needs Trino maintainers' consent first. |
| Upstream perf-PR watcher (growth) | Merged into I3 as its first stage. |
| Change-point alerts and regression sentinel (competitors, bold bets, untapped assets) | Merged into I1 (detection) and I2 (bisection). |
| DuckDB reference answers / cross-engine observatory (competitors, bold bets) | Merged into I8. ScanReport ingestion and Spark are left out as later steps. |
| Per-query noise calibration and public A/A noise floor (untapped assets, growth) | Merged with the "underpowered screen" warning into I5. |
| Community hardware submissions (competitors, growth) | The same idea from two angles, merged into I10. |
| Short-SHA expansion, failure reasons, queued auto-start (user pain) | Merged into I4. |
