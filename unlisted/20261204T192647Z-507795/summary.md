## ldbench: Trino Parquet: decode dictionary IDs in place for integer results

Testing: Measure in-place decoding of nonzero-width dictionary IDs into integer result buffers independently of nullable unpacking. Compare allocation at DictionaryDecoder.read, timed CPU and peak reservation, and verify answer fingerprints.

TPC-DS (derived) SF10, layout `unpartitioned`, 3 measured runs per query (1 warmup, 1 round(s)). Machine: gh-standard: 4x AMD EPYC 7763 64-Core Processor, 15.6 GB · docker, 0 worker(s), 10g / all cpus per node.

| configuration | target | total (common queries) | vs baseline (geomean) | CPU | CPU vs baseline (geomean) | ok | errors | wrong results | validated |
|---|---|---|---|---|---|---|---|---|---|
| baseline-6842ddd2bbde1ba026b3ce3e12c450/default (485-SNAPSHOT) | `github:shohamyamin/trino@6842ddd2bbde1ba026b3ce3e12c450d5d6000ea5` | 21.28 s | baseline | 53.32 s | baseline | 3 | 0 | 0 | 0 |
| change-d10fce3d10ec6651345a87bdeab71b/default (485-SNAPSHOT) | `github:shohamyamin/trino@d10fce3d10ec6651345a87bdeab71b4f0eb2fded` | 21.72 s | +1.7% | 53.26 s | +0.1% | 3 | 0 | 0 | 0 |

**Feature manifest** (commits of each target on top of the baseline `shohamyamin/trino@6842ddd2bbd`):

- **change** `shohamyamin/trino@d10fce3d10e`: 1 commit(s)
  1. Decode Parquet dictionary IDs in place for integer buffers (`d10fce3d10e`)

No significant per-query timing changes.

_Results are derived from TPC-DS and are not comparable to published TPC-DS results._
