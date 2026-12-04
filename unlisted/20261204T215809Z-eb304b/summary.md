## ldbench: Trino sparse grouped counts and nullable reader: OPA repeat with controls

Testing: Test whether the lower OPA peak reservations from quick #38 reproduce in alternating rounds. Compare sparse COUNT alone and with nullable integer unpacking against the pinned fork. Evaluate CPU separately from peak memory, and verify policy checks and answers.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 5 measured runs per query (1 warmup, 2 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 9.87 s | baseline | 14.09 s | baseline | 2 | 0 | 0 | 0 |
| change-bf96417b3208bc672d10e6c938af9f/default (485-SNAPSHOT) | `github:shohamyamin/trino@bf96417b3208bc672d10e6c938af9fe6281417bb` | 10.10 s | +3.0% | 13.99 s | -0.1% | 2 | 0 | 0 | 0 |
| target2-fddf8adc96e05e321cf74cece6af34/default (485-SNAPSHOT) | `github:shohamyamin/trino@fddf8adc96e05e321cf74cece6af34efdf70f6d0` | 9.97 s | +1.9% | 13.81 s | -1.1% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@bf96417b320`: 2 commit(s)
  1. Allocate grouped column count segments on first nonzero write (`fddf8adc96e`)
  1. Expand nullable Parquet int and long values in place (`bf96417b320`)
- **target2** `shohamyamin/trino@fddf8adc96e`: 1 commit(s)
  1. Allocate grouped column count segments on first nonzero write (`fddf8adc96e`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-bf96417b3208bc672d10e6c938af9f/default | target2-fddf8adc96e05e321cf74cece6af34/default |
|---|---|---|---|
| j05_exists | 98 | 98 | 98 |
| j15_exists | 278 | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
