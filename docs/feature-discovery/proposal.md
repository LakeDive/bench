# Proposal: what to build next in LakeDive Bench

Research only: no project code was changed. Supporting files are in this folder: `project-brief.md` (what the project is), `ideas.md` (12 ideas and what was cut), `scores.md` (every score and argument).

## 1. Recommendation

Build **noise-aware verdicts (I5)** first, together with the narrowed **"which signal backs this verdict" (I11)**. Both change the same report code, and their first versions take about a week each. The case comes from the project's own data. Splitting the measured runs of each published or unlisted run by round, so that the same build is compared with itself, the current rule (≥5% change with a 95% interval that excludes 1) flags **357 of 3,659 query results (9.8%)** as significant. Nothing changed in any of them. Comparing the same commit across runs on the same CPU model flags 11% overall and 24% at the `quick` preset's 3 runs per side. Nearly every request so far used `quick`. On a 99-query TPC-DS run, that means about ten false "significant changes" per report. Every other idea depends on this being fixed first. Posting results to Trino PRs (I3) or building trend lines from them (I10, I1) would spread numbers that Trino reviewers cannot yet trust. Fixing the verdicts costs little and needs no new hardware.

## 2. Project goal and current state

**Goal** (stated in `docs/research-and-plan.md`): an open-source, engine-agnostic harness that runs standard analytical benchmarks, tracks results across releases and pull requests, compares engines, measures more than wall time and publishes a readable report. Trino on Iceberg comes first. **Inferred success criterion:** Trino maintainers use these benchmarks when reviewing performance PRs, and that convinces hardware sponsors (`docs/funding.md`).

**Current state.** The harness is broad and works. It has five benchmarks (218 queries), any Trino build as a target, Iceberg layouts, scan metrics, plan diffs, profiling, JMH, load tests and replay. Requests come in through an issue form with an untrusted-code sandbox. There is a React site and an MCP server with 16 tools. It was built by one person in nine days. All 33 benchmark requests come from that author, mostly `quick` screens on free GitHub runners that switch between at least 6 CPU models. The main gaps:
- Verdicts are not calibrated to the noise.
- Validation beyond TPC-H/TPC-DS at SF1 is weak.
- There are no regression alerts.
- There is only one engine.
- There is no dedicated hardware.
- Nothing is posted to `trinodb/trino`.

## 3. Ranking of all scored ideas

Each idea was scored by two independent scorers that saw only the brief, the idea and the rubric. Total = 3 × goal impact + 2 × user value + feasibility + confidence, out of 35.

| rank | idea | avg total | goal | user | feas. | conf. | phase 4 check |
|---|---|---|---|---|---|---|---|
| 1 | I5 Noise-aware verdicts | 26.0 | 4.0 | 3.5 | 3.0 | 4.0 | passed; first version S |
| 2 | I11 Verdicts from hardware-independent counters | 25.5 | 4.0 | 4.0 | 3.0 | 2.5 | **passed only after narrowing**; see §4 |
| 3= | I3 Benchmarking Trino PRs from the PR itself | 25.0 | 4.0 | 3.0 | 4.0 | 3.0 | passed; first version S |
| 3= | I7 Consensus answer ledger across runs | 25.0 | 4.0 | 3.0 | 4.0 | 3.0 | passed; first version S, full M |
| 3= | I10 Results from volunteers' stable hardware | 25.0 | 4.0 | 3.0 | 4.0 | 3.0 | passed; first version S-M |
| 6= | I2 Automatic bisection of a release regression | 24.0 | 4.0 | 3.0 | 3.0 | 3.0 | not checked (6th) |
| 6= | I9 Per-table read breakdown | 24.0 | 3.0 | 3.0 | 5.0 | 4.0 | not checked |
| 8 | I6 Control targets that must match the baseline | 23.5 | 3.0 | 3.0 | 4.5 | 4.0 | not checked |
| 9 | I8 DuckDB as a second engine | 23.0 | 4.0 | 3.0 | 2.0 | 3.0 | not checked |
| 10 | I4 Requests that recover on their own | 21.5 | 2.5 | 3.0 | 4.0 | 4.0 | not checked |
| 11 | I1 Regression alerts on the release series | 20.0 | 3.0 | 2.0 | 4.0 | 3.0 | not checked |
| 12 | I12 Upgrade-readiness report from a production replay | 19.0 | 3.0 | 2.0 | 3.5 | 2.5 | not checked |

No pair of scores differed by more than 7 points, so no third scorer was needed. I did not change any score. My disagreements are listed in §6 and at the end of `scores.md`.

## 4. Finalists

### I5 Noise-aware verdicts — effort: first version S (~1 week), full version M (3-4 weeks)

**Problem.** Today a verdict uses only the executions inside one run. The nominal 5% error rate is really about 10% per query. I re-ran the within-run round split myself with the project's own `stats.ratio_ci` and got 357 / 3,659. At `quick`, the rate is about 24% (72 cross-run pairs, from the phase 4 check). The per-query coefficient of variation is already computed (`stats.summarize`), but it is only shown as a "±N%" hint in `QueryDetail.tsx` and never affects a verdict. The Markdown summary can say only "significant" or "no significant change" (`report/__init__.py:269-281`). Issue #38 (`quick`, -6.9%) was followed by #39 (`standard`, +3.0% / +1.9%), which did not reproduce it.

**Solution.**
- Build noise bands from runs that repeat a baseline. Baseline `9416c945` already has 99 TPC-DS SF10 queries and 43 ClickBench SF10 queries with two or more runs on each of two CPU models.
- Pool the bands per benchmark where per-query data is thin.
- Use the bands to label results "inconclusive" and to warn before a run when the preset × query count cannot detect a 5% change.
- Later, add scheduled A/A runs and a public false-positive-rate page per profile.

**Smallest useful first version.**
- A new `noise.py` that pools executions of the same commit on the same CPU model from the `results` branch.
- `noise.json` in `site.py`.
- An "inconclusive" state, plus a prefilled `standard`/`thorough` follow-up link, in `report/__init__.py`.
- A minimum-detectable-effect warning in `request.py`.
- Tests: stats and reports have none today.

**Expected impact.** Fewer confident claims that are wrong, and fewer follow-up requests like #38 → #39. The docs' "roughly 10% is noise" becomes a measured number per profile, which matters for sponsor and maintainer conversations.

**Risks.** CPU model is a weak key: the same Xeon 6975P-C shows two machine fingerprints, and noisy neighbours are not captured at all. Bands may drift, so "inconclusive" could hide a real change. Most query cells have only one run, so the first version relies on pooled bands. Scheduled A/A runs compete for the free runner.

**Strongest argument against** (scorers). Bands per query and CPU model may never settle on shared runners, and the compute could do more good spent on upstream outreach.

**Measuring success.**
- The false-positive rate on A/A splits after the change, per profile and preset. Today: 9.8% overall, about 24% at `quick`.
- The share of `quick` requests followed by a confirming request on the same commits.
- How often an "inconclusive" result is later shown to be a real change by a `thorough` run.

### I11 (narrowed) Verdicts that name the signal backing them — effort: first version S; instruction counting dropped

**Phase 4 result.** The idea's main new signal, instructions retired, is **not available** on GitHub-hosted runners. `perf_event_open` returns EPERM there ([actions/runner-images#4974](https://github.com/actions/runner-images/issues/4974)). Docker's default seccomp profile blocks it ([async-profiler#292](https://github.com/async-profiler/async-profiler/issues/292)). GCE VMs report the counters as unsupported ([Stack Overflow](https://stackoverflow.com/questions/60988282)), so Colab very likely cannot count them either (inferred). CodSpeed gets low noise on hosted runners by simulating instructions in Valgrind ([python-multipart#278](https://github.com/Kludex/python-multipart/pull/278)), which is not viable for a multi-node JVM. **The full idea is dropped.** The narrowed idea passes. Its scores applied to the original idea, so treat its rank as an upper bound.

**Problem.** `analyze` already finds wall, CPU, input-byte (≥10%) and plan changes separately. But no verdict says which signal backs it. Many deterministic counters are collected and never used in a verdict: processed rows, exchange bytes, spill, files and manifests scanned, dynamic filters, result fingerprint. The site's Verdict card counts faster/slower from point ratios (≤0.95 / ≥1.05), not intervals (`RunDetailPage.tsx:178-179`).

**Solution and first version.** Add a per-query diff of the deterministic counters to `analyze`. Each verdict then carries one line naming its backing, for example "slower: CPU +12% [CI], plan unchanged, rows read unchanged". Show it in the Markdown summary, `payload()`, the Run detail verdict card and Compare. Base the card on intervals.

**Expected impact.** Reviewers can tell "the plan changed and reads 30% fewer files" (stable on any runner) from "CPU -4% on a noisy runner". It works with I5's labels.

**Risks.** Counters that look deterministic, such as rows read, can drift with dynamic-filter timing, so each one needs a variance check. CPU-path optimisations change no counter. For the author's Parquet-decoding and hash-join work, the verdict will honestly say "CPU time only".

**Strongest argument against** (scorers). Without instruction counts, this mostly re-ranks metrics the summary already reports.

**Measuring success.** The share of significant changes in published reports that come with at least one deterministic signal. The number of verdicts whose deterministic signal and timing disagree, reviewed by hand.

### I7 Consensus answer ledger — effort: first version S (~1 week), full version M

**Phase 4 result.** The idea passes. It also found a problem in today's check: the result fingerprint hashes rows **in the order the engine returned them** and formats floats as `.2f` with no tolerance (`validate.py:35-43`, which I checked). On the `results` branch, 65 of 500 (benchmark, SF, dataset, query) keys have more than one fingerprint. In 64 of them, configurations of **one run** already disagree, so `results_differ` is noisy today. TPC-DS SF1 q66 and q77 matched the official answers and still got different fingerprints. Sorting rows and rounding removes 20 of 63 conflicts. The other 43 are mostly ClickBench `ORDER BY ... LIMIT` ties and float `AVG`.

**Problem.** At SF10+, for ClickBench, `hierarchy` and `logistics`, the only correctness check is agreement inside one run. That misses a bug shared by every configuration. Issues #16, #22, #27, #39 and #44 all show `validated = 0`.

**Solution and first version.**
- Add a normalised `answer_key` in `validate.py` that sorts rows unless the ordering is total and applies the TPC tolerance.
- Build `ledger.json` in `site.py` from **published runs only**, keyed by benchmark, SF, layout, writer, generator/loader version, SQL hash and query.
- Mark keys as consensus (≥2 runs agree) or nondeterministic (disagreement inside one run).
- Flag `disagrees_with_consensus` in `analyze`.
- The full version adds per-query `nondeterministic` hints in `benchmark.yaml`, a publish-time warning, an MCP field and a dataset content hash.

**Expected impact.** Fewer false `results_differ` flags straight away, and "a fast wrong answer is a failure" enforced beyond SF1 for queries with consensus.

**Risks.** A bug present since the first recorded release becomes the consensus answer. About 25 published runs from one author is a thin base. Results over 1,000 rows keep only the fingerprint, so they cannot be re-normalised retroactively. Unlisted runs come from untrusted code and must stay out of the consensus.

**Strongest argument against** (scorers). Consensus suggests correctness without proving it, and it can flag a legitimate correctness fix as wrong.

**Measuring success.**
- Within-run `results_differ` flags before and after normalisation. Today 64 keys are affected.
- The number of consensus keys at SF10+.
- Every ledger mismatch triaged as bug, nondeterminism or fix.

### I3 Benchmarking Trino PRs from the PR itself — effort: first version S (~1 week); GitHub App version L

**Phase 4 result.** The idea passes, and most of the pieces exist:
- `pr:N` / `pr-base:N` resolution (`target.py:167-185`).
- `ldbench request from-json` (`cli.py:1074`).
- The untrusted run path, with unlisted-only publishing.
- A "Copy PR-ready Markdown" button that also works on unlisted pages (`RunDetailPage.tsx:300-318`).

Missing: a scheduled poller and a PR filter. On 10 Dec 2026, `trinodb/trino` had 356 open PRs. 34 mention "Improve performance" and 7 carry `label:performance`. The matches include non-engine PRs (a JDBC fix, Maven build times), so the filter needs tuning. A source build with a warm Maven cache took about 2 minutes. A `quick` free-runner request took 12-15 minutes. Each PR needs two builds, because the merge base is almost never cached.

**Problem.** Trino contributors paste hand-run numbers into PRs ([trinodb/trino#20274](https://github.com/trinodb/trino/pull/20274) is one example), and reviewers have no common format. Nothing from this project reaches `trinodb/trino`.

**Solution and first version.**
- A new `pr-watch.yml` cron searches PRs and skips head SHAs it has already run.
- It calls `benchmark.yml` with `quick`, `publish: false` and **`auto_approved: true`**.
- It records the share link in an index the maintainer can read.

Nothing is posted upstream. Authors can choose to paste the existing Markdown block. The GitHub App with `/ldbench` comments comes later, once the Trino maintainers agree.

**Safety catch found in the code.** A run counts as untrusted only when the request has `auto_approved` set (`cli.py:1038`). A scheduled workflow that calls `benchmark.yml` without it would build arbitrary upstream PR code on the **trusted** path, which has image-cache push, cache saves and inherited secrets. The poller must set the flag. It also needs its own concurrency limit, because the per-person cap of 3 only counts issues.

**Expected impact.** A steady flow of screened upstream PRs. This is the "few weeks of published PR results" that `docs/funding.md` asks for before approaching sponsors, and the first contact point with Trino contributors.

**Risks.** Showing noisy `quick` verdicts to upstream authors before I5/I11 ship. Filter precision. Build time growing if the Maven cache goes stale, because only trusted runs save it.

**Strongest argument against** (scorers). Unsolicited numbers from noisy runners, sent before maintainers agree, could hurt credibility more than they build adoption.

**Measuring success.**
- PRs screened per week.
- Links from `trinodb/trino` PRs back to `bench.lakedive.org`, which can be found with GitHub search.
- PR authors who open their own request after seeing a screen.
- Any reply from Trino maintainers on the GitHub App.

### I10 Results from volunteers' stable hardware — effort: first version S-M (1-2 weeks), full version M

**Phase 4 result.** The idea passes, with two prerequisites:
- `external --publish` exists, but it pushes directly to the `results` branch, needs write access and records no origin (`cli.py:671-693`, `publishing.py:52-75`).
- The machine fingerprint is entirely self-reported (`machine.py:134`), and `site.py` trusts every field.

**Security finding (inferred, not tested).** `site.py:417-428` copies every `profiles/**/*.html` from a run onto the site origin. A submitted run could carry same-origin HTML on the domain that serves the SSO "My runs" page. A malformed `result.json` would also break the whole site build (`site.py:80, 86`). Accepting outside submissions needs a strict file allow-list and key guards.

**Problem.** No dedicated hardware exists (all such profiles are `planned`), so there is no stable long-term trend line, and no users beyond the author.

**Solution and first version.**
- `ldbench submit` runs the release-watch preset and writes a bundle with only `result.json`, marked `origin: community` with the submitter's handle.
- A `submission-check.yml` on PRs to the `results` branch checks the schema, harness version, dataset row counts and validation status, rejects extra files and requires a maintainer review.
- `site.py` guards missing keys and labels community series.
- The Releases page shows a "community hardware" badge.

**Expected impact.** If volunteers exist: stable release series before any sponsor, and listed outside users.

**Risks.** Timings cannot be verified, so trust rests on the submitter and on review. There is no evidence that any volunteer exists.

**Strongest argument against** (scorers). There are no outside users today, so there may be nobody to submit, and numbers nobody can reproduce could weaken upstream trust.

**Measuring success.** Distinct volunteer machines submitting at least 3 consecutive releases. Agreement of their plan hashes and fingerprints with hosted runs.

## 5. Suggested build order

| step | build | effort | depends on | why here |
|---|---|---|---|---|
| 1 | I5 first version (noise bands from existing runs, "inconclusive", pre-run warning) **+** I11 first version (backing signal per verdict, verdict card on intervals) | S + S, about 2 weeks together | — | Same files (`report/__init__.py`, `RunDetailPage.tsx`, `request.py`). Every later step shows these verdicts to someone. Adds the first tests for stats and reports. |
| 2 | I7 first version (normalised `answer_key`, ledger from published runs) | S | — (can run alongside step 1) | Fixes the noisy within-run `results_differ` now and strengthens validation before anything goes upstream. |
| 3 | Short-SHA expansion and failure reason in the bot comment (part of I4) | S (days) | — | Cheap. #41 lost a run to it, and the PR poller in step 4 must not hit the same fetch failure. |
| 4 | I3 first version (`pr-watch.yml`, untrusted path, own concurrency limit) | S | 1 (honest verdicts), 3 | Starts building the PR record that `docs/funding.md` asks for. |
| 5 | I5 full version (scheduled A/A runs, public false-positive page) | M | 1 | Gives a measured noise number for the sponsor conversation and the Trino maintainer conversation. |
| 6 | Decide on I10 after asking whether any operator would submit; if yes, harden `site.py` first (allow-list, key guards) | S-M | 1, `site.py` hardening | Only worth building if a volunteer exists. |
| later | I3 GitHub App (needs Trino maintainers' consent); I1 → I2 (alerts, then bisection) once a stable machine exists; I8 DuckDB | L / M / L | maintainer consent; hardware; decoupling Trino from the core | Larger bets that depend on outside events. |

## 6. Ideas not recommended now

- **I2 Automatic bisection.** It needs reliable regression flags (I1) and builds 7-10 commits per search. It is worth doing once a dedicated machine exists, not before.
- **I9 Per-table read breakdown.** Useful and cheap, since `inputs[]` is collected and never read, but it is diagnostic detail. Do it as an add-on whenever someone works on the Compare page.
- **I6 Control targets.** I5 covers its purpose for every request, not only feature-flagged ones. Revisit if flagged-PR controls stay common.
- **I8 DuckDB as a second engine.** It serves a stated goal, but needs the Trino imports decoupled from the core and SQLGlot translation of five suites. I7 closes more of the validation gap for far less.
- **I4 Requests that recover on their own.** It scored low on goal impact. Its short-SHA part is still in the build order as step 3. The auto-start queue can wait until there is more than one user.
- **I1 Regression alerts.** Both scorers worried about cross-machine noise. **I disagree in part:** `sweep` runs all releases in one job on one machine, so a change-point check inside one sweep avoids that noise. Hold it until the release series come from a stable machine.
- **I12 Upgrade-readiness replay report.** It serves on-prem operators, and there are none yet. Impersonation on clusters with authentication cannot be tested without one.
- **Cut before scoring** (see `ideas.md`): impact by query tag (already exists in `TagBreakdown.tsx` and the MCP `compare_configs`), a summary across related requests, a release-notes claim checker, and embeddable badges.

## 7. Assumptions and open questions

**Assumptions**
- The noise figures (9.8% within-run, 11% / 24% cross-run) come from the 53 runs on the `results` branch, mostly on `gh-standard` and almost all from one author. They may differ on Colab or on future hardware. I re-checked the within-run figure myself. The cross-run figures come from the phase 4 subagent and were not re-checked.
- "Upstream adoption leads to sponsors" is inferred from `docs/funding.md`. No goal or metric is stated anywhere.
- The open-PR counts for `trinodb/trino` are a one-day snapshot from GitHub search.
- The XSS and site-build-breakage risks in I10 were read from the code and not tested.

**Questions for you that could change the ranking**
1. **Who is this for in the next three months?** If the main user stays you, screening your own Trino changes, I5 + I11 are clearly first. If the priority is getting Trino maintainers on board, I3 moves up, but only after step 1.
2. **Have you talked to Trino maintainers?** Any signal for or against PR benchmarks changes I3's value and decides whether the GitHub App is worth planning.
3. **Is dedicated hardware coming soon?** For example, registering the Oracle Always Free A1 runner, which `docs/funding.md` lists as step 1. If yes, I1 and I2 become much more valuable, and I10 matters less.
4. **Do you know any on-prem operator or volunteer with a stable machine?** Without one, I10 and I12 should stay parked.
5. **Is the cross-engine goal (I8) still a near-term aim, or a long-term one?** The landing page promises DuckDB and Spark. If that promise matters to sponsors such as Iceberg vendors, I8 should move ahead of I10.
6. **Can the free-runner budget absorb scheduled work?** I5's A/A runs and I3's poller both compete with your own requests.
