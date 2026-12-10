# Scores

Each idea was scored by two new subagents that saw only `project-brief.md`, that one idea's text from `ideas.md`, and the rubric. They did not see the idea's source angle, the other ideas, any other scores or the coordinator's opinion. They were told not to read code or search the web.

The first batch of scorers could not read the idea files: they had been written to `/tmp`, which subagents cannot see. Those runs returned no scores and were discarded. Every idea was then re-scored with the files in the workspace. All scores below come from that second batch.

**Rubric.** Each criterion is scored 1-5. Total = 3 × goal impact + 2 × user value + feasibility + confidence, out of 35. No pair of totals differed by more than 7 points, so no third scorer was needed. The coordinator did not adjust any score; disagreements are listed at the end and repeated in `proposal.md`.

## Ranking

| rank | idea | A: G/U/F/C = total | B: G/U/F/C = total | avg total | avg goal |
|---|---|---|---|---|---|
| 1 | I5 Noise-aware verdicts | 4/4/3/4 = 27 | 4/3/3/4 = 25 | **26.0** | 4.0 |
| 2 | I11 Verdicts from hardware-independent counters | 4/4/3/3 = 26 | 4/4/3/2 = 25 | **25.5** | 4.0 |
| 3= | I3 Benchmarking Trino PRs from the PR itself | 4/3/4/3 = 25 | 4/3/4/3 = 25 | **25.0** | 4.0 |
| 3= | I7 Consensus answer ledger across runs | 4/3/4/3 = 25 | 4/3/4/3 = 25 | **25.0** | 4.0 |
| 3= | I10 Results from volunteers' stable hardware | 4/3/4/3 = 25 | 4/3/4/3 = 25 | **25.0** | 4.0 |
| 6= | I2 Automatic bisection of a release regression | 4/3/3/3 = 24 | 4/3/3/3 = 24 | **24.0** | 4.0 |
| 6= | I9 Per-table read breakdown | 3/3/5/4 = 24 | 3/3/5/4 = 24 | **24.0** | 3.0 |
| 8 | I6 Control targets that must match the baseline | 3/3/4/4 = 23 | 3/3/5/4 = 24 | **23.5** | 3.0 |
| 9 | I8 DuckDB as a second engine | 4/3/2/3 = 23 | 4/3/2/3 = 23 | **23.0** | 4.0 |
| 10 | I4 Requests that recover on their own | 2/3/4/4 = 20 | 3/3/4/4 = 23 | **21.5** | 2.5 |
| 11 | I1 Regression alerts on the release series | 3/2/4/3 = 20 | 3/2/4/3 = 20 | **20.0** | 3.0 |
| 12 | I12 Upgrade-readiness report from a production replay | 3/2/4/3 = 20 | 3/2/3/2 = 18 | **19.0** | 3.0 |

G = goal impact, U = user value, F = feasibility, C = confidence. Largest gap between two scorers: I4 (3 points) and I12 (2 points).

The finalists for phase 4 are the five highest averages among ideas whose average goal impact is at least 4: I5, I11, I3, I7, I10. I2 (24.0, goal 4.0) is the next qualifier.

## Reasoning and strongest argument against, per scorer

### I1 Regression alerts on the release series (20.0)
- **A.** G3: the goal includes release tracking, but noisy runners limit how much signal alerts can carry. U2: the only visible user screens PRs and does not watch releases. F4: the series already exist and the workflow has `issues: write`. C3: the gap is documented, but "series long and stable enough" is shaky. *Against:* without dedicated hardware, release-to-release steps mostly reflect machine variance, and false alerts would cost trust with Trino maintainers.
- **B.** G3: the brief says only comparisons within one run are reliable. U2: it mainly helps project maintainers. F4: contained, though the missing `secrets: inherit` may need fixing first. C3: same assumption problem (6 CPU models, ~10% noise). *Against:* the detector would mostly flag hardware changes before stable hardware exists.

### I2 Automatic bisection of a release regression (24.0)
- **A.** G4: commit-level attribution is what gets Trino maintainers to adopt the service, and comparing inside one run avoids cross-run noise. U3: high value for maintainers, but used rarely at first. F3: the pieces exist, but the workflow, query selection, and the 6 h / 10 GB budget are untested. C3: the building blocks and Chromium precedent are concrete, but the budget is assumed. *Against:* it only pays off once changes are flagged reliably, and the early bisection steps can pick the wrong half when the effect is under the noise floor.
- **B.** G4: actionable upstream findings, built on within-run comparisons. U3: `release-watch` covers only TPC-H/TPC-DS SF1. F3: 7-10 builds in one job is untested. C3: no sign of demand, and it depends on I1. *Against:* without detection, it could spend hours of builds chasing noise.

### I3 Benchmarking Trino PRs from the PR itself (25.0)
- **A.** G4: it goes straight at upstream adoption, but the first version posts nothing upstream. U3: a common format, but `quick` runs on free runners are often inconclusive. F4: mostly glue code on existing targets and workflows. C3: precedent exists, but maintainers' interest and the PR filter are unverified. *Against:* unsolicited numbers from noisy hardware, before maintainers agree, could hurt credibility more than they build adoption.
- **B.** Same scores and reasoning: adoption still depends on contributors copying the block, and noise limits trust. *Against:* unrequested numbers with weak validation beyond SF1 could damage the credibility that the funding path depends on.

### I4 Requests that recover on their own (21.5)
- **A.** G2: it lowers friction but does not touch the main goal gaps. U3: real annoyances, but there is one user. F4: local fixes, plus a trigger when a run finishes. C4: each problem is backed by a concrete issue. *Against:* it polishes a flow that nobody else uses yet.
- **B.** G3: fewer lost runs make PR benchmarking smoother. U3: #41 lost hours to a short SHA. F4: small changes, with care needed around queue concurrency. C4. *Against:* the one user works around these in minutes. (Scorer B's arithmetic line contained a self-correction; the final total is 23.)

### I5 Noise-aware verdicts (26.0)
- **A.** G4: trust in free-runner numbers is the bottleneck to adoption and sponsors. U4: almost every request is a `quick` screen, and 16 of 24 ended with no significant change. F3: A/A workflows, a noise model, a power check, bot changes and a page take a few weeks, and stats has no tests. C4: concrete numbers (baselines repeated 24 and 19 times, the #38 → #39 reversal). *Against:* bands per query and CPU model may need many A/A runs, may drift, and the compute might do more good spent on upstream outreach.
- **B.** G4. U3: removes the quick → standard repeat, but there is one user. F3. C4. *Against:* the CPU model changes unpredictably, so the bands may never settle and the samples may stay too thin.

### I6 Control targets that must match the baseline (23.5)
- **A.** G3: a credible in-run noise estimate, but not the bigger gaps. U3: useful for feature-flagged PRs. F4: a request field plus report logic. C4: #41, #42 and #44 show controls being written by hand. *Against:* only the author does this, and it saves interpretation work rather than fixing adoption.
- **B.** G3, U3, F5: a ±5% check on existing statistics. C4. *Against:* a general A/A noise estimate would cover every request, not just flagged ones.

### I7 Consensus answer ledger across runs (25.0)
- **A.** G4: it gives "a fast wrong answer is a failure" a real check beyond SF1, though consensus suggests correctness without proving it. U3: limited by one user and mostly `quick` screens. F4: fingerprints exist and `site.py` already indexes across runs. C3: 42 of 414 keys conflict, but how many are bugs is unknown. *Against:* with about 52 runs, consensus may be thin, and a bug present since the first release becomes the accepted answer.
- **B.** Same scores. *Against:* it misses bugs that have always been there, can flag a real correctness fix as wrong, and nondeterministic keys need manual triage.

### I8 DuckDB as a second engine (23.0)
- **A.** G4: meets two unmet stated goals (comparing engines, validation beyond SF1). U3: the author screens Trino changes and has no need for DuckDB timings. F2: core modules import Trino directly, and SQLGlot translation of five suites is unproven. C3: DuckDB reading REST-catalog tables is unverified. *Against:* it spreads effort away from the Trino PR workflow, and dialect and numeric differences could create false mismatches.
- **B.** Same scores. *Against:* reference answers from a pinned Trino could close the validation gap more cheaply, and the OPA-based logistics queries may not translate to DuckDB at all.

### I9 Per-table read breakdown (24.0)
- **A.** G3: adds detail to an existing metric. U3: the author's OPA and Parquet work fits it. F5: the data is already recorded. C4: a grep shows the data is never read. *Against:* it explains a small set of results and does nothing for trust or adoption.
- **B.** Same scores. *Against:* it is diagnostic detail, while the project's bigger risks are trust and adoption.

### I10 Results from volunteers' stable hardware (25.0)
- **A.** G4: addresses both no stable trend line (gap 4) and no outside users (gap 9). U3: depends on volunteers appearing. F4: a submit command, CI checks and a site label. C3: ClickBench is a precedent, but nothing shows operators want to contribute. *Against:* zero outside users today, and self-submitted results are only as trustworthy as the submitter.
- **B.** Same scores. *Against:* there may be no volunteers, and numbers nobody can reproduce could weaken upstream trust.

### I11 Verdicts from hardware-independent counters (25.5)
- **A.** G4: deals directly with the ~10% noise constraint. U4: helps the main use case (`quick` screens) and removes repeat requests. F3: instruction counting needs new collection, and counters may be missing on VMs. C3: method proven elsewhere, unmeasured here. *Against:* if instruction counts are missing or noisy, what remains is metrics already flagged, and those miss CPU-bound improvements, which are exactly the author's optimisations.
- **B.** G4, U4, F3, C2: the central assumption is unmeasured. *Against:* without counters it shrinks to re-ranking metrics the summary already reports.

### I12 Upgrade-readiness report from a production replay (19.0)
- **A.** G3: fits the mission but targets operators, not PR review. U2: no operator users. F4: most parts exist. C3: demand is assumed. *Against:* it serves a group that does not exist yet and depends on unverified impersonation; production clusters add noise.
- **B.** G3, U2, F3, C2. *Against:* there are no on-prem operators, and the hardest part cannot be tested without one.

## Where the coordinator disagrees (scores unchanged)

- **I1 is probably underrated.** Both scorers assumed release series mix machines. But `sweep` runs every release in one job on one machine, and `site.py` groups series by machine fingerprint. A change-point check *within one sweep* is not exposed to the cross-run noise they cite. The low user-value score (2) is fair while the author is the only user. I2 depends on I1, or on a manual flag.
- **I4 is underrated for its cost.** It is the cheapest item on the list, and one part fixes a real failure (short SHAs, #41), not just an annoyance. It does not change the goal, but it should ship as hygiene whatever is chosen.
- **I10's confidence may be too generous.** There is no evidence of any volunteer with dedicated hardware. ClickBench's precedent comes from a project with a large existing audience, which LakeDive Bench does not have yet.
- **I11 overlaps I5.** Both scorers rated I11's goal impact and user value as high as I5's, while flagging that its key signal (instructions retired on GitHub VMs) is unmeasured. A cheap spike would settle this before either is built.
