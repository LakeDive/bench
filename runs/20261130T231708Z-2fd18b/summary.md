## ldbench: Final PR check: correlated aggregate window (pr/correlated-aggregate-window) vs upstream-9416c94

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-9416c945ebc47ccf026557e5455c57/default (485-SNAPSHOT) | `github:trinodb/trino@9416c945ebc47ccf026557e5455c576f0124a7a5` | 204.04 s | baseline | 549.92 s | baseline | 99 | 0 | 0 | 0 |
| change-dbfc5d09a647279cea73eec19703d5/default (485-SNAPSHOT) | `github:shohamyamin/trino@dbfc5d09a647279cea73eec19703d5526f70edea` | 203.16 s | -2.4% | 549.84 s | -1.9% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `upstream-9416c94` (`trinodb/trino@9416c945ebc`)):

- **change** `pr/correlated-aggregate-window` (`shohamyamin/trino@dbfc5d09a64`): 1 commit(s)
  1. Rewrite self aggregations to window functions (`dbfc5d09a64`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q32 | change-dbfc5d09a647279cea73eec19703d5/default | -48.1% [-58%, -39%] | yes |
| q92 | change-dbfc5d09a647279cea73eec19703d5/default | -42.8% [-50%, -36%] | yes |
| q73 | change-dbfc5d09a647279cea73eec19703d5/default | -10.7% [-28%, -0%] | yes |
| q74 | change-dbfc5d09a647279cea73eec19703d5/default | -6.3% [-11%, -1%] | yes |
| q70 | change-dbfc5d09a647279cea73eec19703d5/default | -6.3% [-10%, -3%] | yes |
| q69 | change-dbfc5d09a647279cea73eec19703d5/default | -5.7% [-11%, -2%] | yes |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q32 | change-dbfc5d09a647279cea73eec19703d5/default | -59.9% [-66%, -47%] | yes |
| q92 | change-dbfc5d09a647279cea73eec19703d5/default | -49.0% [-55%, -47%] | yes |
| q41 | change-dbfc5d09a647279cea73eec19703d5/default | -15.4% [-25%, -8%] | yes |
| q96 | change-dbfc5d09a647279cea73eec19703d5/default | -10.5% [-19%, -2%] | yes |
| q73 | change-dbfc5d09a647279cea73eec19703d5/default | -6.2% [-15%, -0%] | yes |
| q82 | change-dbfc5d09a647279cea73eec19703d5/default | -5.1% [-13%, -3%] | yes |

**Bytes read from storage changed** (≥10%; pruning or pushdown changed):

| query | configuration | baseline | this configuration | change | plan changed |
|---|---|---|---|---|---|
| q32 | change-dbfc5d09a647279cea73eec19703d5/default | 124.0 MB | 62.2 MB | -49.8% | yes |
| q92 | change-dbfc5d09a647279cea73eec19703d5/default | 79.0 MB | 39.7 MB | -49.7% | yes |

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
