## ldbench: Columnar filter fast path on top of Trino PR 32564

Testing: Companion to #53. Same base (242413c, the base of trinodb/trino#32564): #32564 alone and #32564 with the columnar filter fast path commits (raw array range filters plus one-pass BETWEEN) on top.

TPC-DS (derived) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x Intel(R) Xeon(R) 6975P-C, 15.3 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-32564/default (485-SNAPSHOT) | `pr-base:32564` | 212.36 s | baseline | 578.41 s | baseline | 99 | 0 | 0 | 0 |
| change-32564/default (485-SNAPSHOT) | `pr:32564` | 186.71 s | -13.5% | 482.25 s | -21.3% | 99 | 0 | 0 | 0 |
| target2-columnar-fastpath-plus-32564/default (485-SNAPSHOT) | `github:shohamyamin/trino@bench/columnar-fastpath-plus-32564` | 188.45 s | -13.8% | 485.64 s | -23.1% | 99 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `trinodb/trino@242413c1dad`, PR trinodb/trino#32564: Optimize columnar filters, hashing, dynamic filters, group-by, and hash joins):

- **change** `wendigo/trino@b28f3ac9585`, PR trinodb/trino#32564: Optimize columnar filters, hashing, dynamic filters, group-by, and hash joins: 8 commit(s)
  1. Add ColumnarFilterLoopGenerator for filter loops (`874d11a89e4`)
  1. Use ColumnarFilterLoopGenerator in Call/In filters (`c933fe88a19`)
  1. Hoist null checks and inline primitive hashing (`d05f2834051`)
  1. Optimize JoinDomainBuilder for direct long types (`fe690df3efa`)
  1. Batch BigintGroupByHash probes and dense rehash (`68319134776`)
  1. Add JoinOutputGatherer and join capability hooks (`f8de9180035`)
  1. Vectorize PagesHash, JoinHash, OuterLookupSource (`7778d11e0df`)
  1. Batch output and probing in non-spilling joins (`b28f3ac9585`)
- **target2** `bench/columnar-fastpath-plus-32564` (`shohamyamin/trino@29899322da2`): 10 commit(s)
  1. Add ColumnarFilterLoopGenerator for filter loops (`874d11a89e4`)
  1. Use ColumnarFilterLoopGenerator in Call/In filters (`c933fe88a19`)
  1. Hoist null checks and inline primitive hashing (`d05f2834051`)
  1. Optimize JoinDomainBuilder for direct long types (`fe690df3efa`)
  1. Batch BigintGroupByHash probes and dense rehash (`68319134776`)
  1. Add JoinOutputGatherer and join capability hooks (`f8de9180035`)
  1. Vectorize PagesHash, JoinHash, OuterLookupSource (`7778d11e0df`)
  1. Batch output and probing in non-spilling joins (`b28f3ac9585`)
  1. Evaluate numeric comparisons with raw array loops (`05869b5643e`)
  1. Evaluate BETWEEN comparisons in one pass (`29899322da2`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q69 | target2-columnar-fastpath-plus-32564/default | -32.7% [-35%, -30%] |  |
| q09 | target2-columnar-fastpath-plus-32564/default | -32.7% [-36%, -30%] |  |
| q55 | target2-columnar-fastpath-plus-32564/default | -29.0% [-35%, -23%] |  |
| q14 | target2-columnar-fastpath-plus-32564/default | -28.4% [-31%, -26%] |  |
| q69 | change-32564/default | -28.3% [-33%, -26%] |  |
| q09 | change-32564/default | -28.1% [-31%, -24%] |  |
| q55 | change-32564/default | -27.8% [-34%, -22%] |  |
| q14 | change-32564/default | -27.4% [-31%, -24%] |  |
| q42 | target2-columnar-fastpath-plus-32564/default | -27.0% [-33%, -16%] |  |
| q92 | target2-columnar-fastpath-plus-32564/default | -27.0% [-34%, -13%] |  |
| q99 | change-32564/default | -26.7% [-30%, -21%] |  |
| q52 | target2-columnar-fastpath-plus-32564/default | -26.5% [-32%, -17%] |  |
| q99 | target2-columnar-fastpath-plus-32564/default | -26.3% [-29%, -22%] |  |
| q70 | target2-columnar-fastpath-plus-32564/default | -25.0% [-26%, -23%] |  |
| q42 | change-32564/default | -24.3% [-31%, -17%] |  |

147 significant changes in total (147 faster, 0 slower); the 15 largest are listed, all are in the report.

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q69 | target2-columnar-fastpath-plus-32564/default | -47.4% [-49%, -46%] |  |
| q32 | target2-columnar-fastpath-plus-32564/default | -46.9% [-51%, -36%] |  |
| q10 | target2-columnar-fastpath-plus-32564/default | -46.8% [-49%, -46%] |  |
| q09 | target2-columnar-fastpath-plus-32564/default | -43.8% [-44%, -43%] |  |
| q32 | change-32564/default | -43.4% [-47%, -33%] |  |
| q69 | change-32564/default | -43.1% [-45%, -42%] |  |
| q20 | target2-columnar-fastpath-plus-32564/default | -41.7% [-51%, -39%] |  |
| q10 | change-32564/default | -40.5% [-44%, -39%] |  |
| q92 | target2-columnar-fastpath-plus-32564/default | -40.3% [-49%, -35%] |  |
| q42 | target2-columnar-fastpath-plus-32564/default | -39.7% [-41%, -38%] |  |
| q52 | target2-columnar-fastpath-plus-32564/default | -39.6% [-41%, -35%] |  |
| q55 | target2-columnar-fastpath-plus-32564/default | -39.2% [-41%, -37%] |  |
| q06 | target2-columnar-fastpath-plus-32564/default | -38.1% [-41%, -36%] |  |
| q09 | change-32564/default | -37.8% [-39%, -37%] |  |
| q20 | change-32564/default | -37.0% [-47%, -33%] |  |

181 significant CPU time changes in total; the 15 largest are listed.

**Result sets differ between configurations:** q44, q65, q71

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
