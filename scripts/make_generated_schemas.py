#!/usr/bin/env python3
"""Write benchmarks/<name>/schema.yaml for the benchmarks whose data ldbench generates itself:

* hierarchy: the TPC-DS tables it reuses (tpcds/schema.yaml) plus the hierarchy tables (hiergen.TABLES)
* logistics: the tables of loggen.TABLES (the empty meta_ tables are created by check-sql from the generator spec)
* ssb: the tables of ssbgen.TABLES

`ldbench check-sql` creates empty tables from schema.yaml. Re-run after changing a generator:

    uv run python scripts/make_generated_schemas.py
"""

import yaml

from ldbench import benchmarks, hiergen, loggen, ssbgen

HEADER = ("# Column names and types of the tables after load. Written by scripts/make_generated_schemas.py from\n"
          "# {source}; used to create empty tables for SQL checks.\n")


def write(name: str, tables: dict, source: str) -> None:
    out = benchmarks.BENCH_DIR / name / "schema.yaml"
    out.write_text(HEADER.format(source=source)
                   + yaml.safe_dump({"tables": tables}, sort_keys=False, default_flow_style=None, width=110))
    print(f"wrote {out}")


def main() -> None:
    bench = benchmarks.load("hierarchy")
    tpcds = yaml.safe_load((benchmarks.BENCH_DIR / "tpcds" / "schema.yaml").read_text())["tables"]
    write("hierarchy", {t: [list(c) for c in (tpcds[t] if t in tpcds else hiergen.TABLES[t])] for t in bench.tables},
          "tpcds/schema.yaml and hiergen.TABLES")
    bench = benchmarks.load("logistics")
    write("logistics", {t: [list(c) for c in loggen.TABLES[t]] for t in bench.tables}, "loggen.TABLES")
    bench = benchmarks.load("ssb")
    write("ssb", {t: [list(c) for c in ssbgen.TABLES[t]] for t in bench.tables}, "ssbgen.TABLES")


if __name__ == "__main__":
    main()
