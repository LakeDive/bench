## ldbench: Trino grouped COUNT(column): allocate only segments with nonzero counts

Testing: Measure lazy grouped column-count state under canonical OPA entitlement queries with mixed grouping sets. Compare timed CPU, wall, planning, peak reservation, answer fingerprints and policy checks; profile state allocations.

Logistics access control (ldbench) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 9V74 80-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 8.70 s | baseline | 12.26 s | baseline | 2 | 0 | 0 | 0 |
| change-fddf8adc96e05e321cf74cece6af34/default (485-SNAPSHOT) | `github:shohamyamin/trino@fddf8adc96e05e321cf74cece6af34efdf70f6d0` | 8.15 s | -6.9% | 11.51 s | -6.6% | 2 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@fddf8adc96e`: 1 commit(s)
  1. Allocate grouped column count segments on first nonzero write (`fddf8adc96e`)

No significant per-query timing changes.

<details><summary>Requests to OPA per query (median)</summary>

| query | baseline-6842ddd2bbde1ba026b3ce3e12c450/default | change-fddf8adc96e05e321cf74cece6af34/default |
|---|---|---|
| j05_exists | 98 | 98 |
| j15_exists | 278 | 278 |

</details>

_ldbench benchmark with generated data; results are only comparable between configurations of a run._
