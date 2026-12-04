## ldbench: Trino sparse grouped counts and nullable reader: TPC-DS and dense guards

Testing: Independently measure combined sparse COUNT and nullable reader against the pinned fork and sparse COUNT alone. Score targets separately from quick guards; check dense group overhead, answers, planning, peak reservation and guard q36.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 32.63 s | baseline | 73.67 s | baseline | 12 | 0 | 0 | 0 |
| change-bf96417b3208bc672d10e6c938af9f/default (485-SNAPSHOT) | `github:shohamyamin/trino@bf96417b3208bc672d10e6c938af9fe6281417bb` | 32.02 s | -2.3% | 73.70 s | -0.8% | 12 | 0 | 0 | 0 |
| target2-fddf8adc96e05e321cf74cece6af34/default (485-SNAPSHOT) | `github:shohamyamin/trino@fddf8adc96e05e321cf74cece6af34efdf70f6d0` | 33.66 s | +3.6% | 78.13 s | +4.8% | 12 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@bf96417b320`: 2 commit(s)
  1. Allocate grouped column count segments on first nonzero write (`fddf8adc96e`)
  1. Expand nullable Parquet int and long values in place (`bf96417b320`)
- **target2** `shohamyamin/trino@fddf8adc96e`: 1 commit(s)
  1. Allocate grouped column count segments on first nonzero write (`fddf8adc96e`)

**Significant changes** (≥5%, 95% CI excludes no change; negative = faster):

| query | configuration | change [95% CI] | plan changed |
|---|---|---|---|
| q42 | target2-fddf8adc96e05e321cf74cece6af34/default | +13.3% [+4%, +24%] |  |

**Significant CPU time changes** (≥5%, 95% CI excludes no change):

| query | configuration | CPU change [95% CI] | plan changed |
|---|---|---|---|
| q14 | target2-fddf8adc96e05e321cf74cece6af34/default | +8.8% [+5%, +12%] |  |
| q42 | target2-fddf8adc96e05e321cf74cece6af34/default | +9.0% [+7%, +24%] |  |
| q19 | change-bf96417b3208bc672d10e6c938af9f/default | +10.1% [+2%, +13%] |  |
| q19 | target2-fddf8adc96e05e321cf74cece6af34/default | +14.5% [+9%, +19%] |  |
| q98 | target2-fddf8adc96e05e321cf74cece6af34/default | +22.7% [+4%, +23%] |  |

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
