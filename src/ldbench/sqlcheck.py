"""Cheap SQL compatibility check: plan every query of a benchmark on a target engine
against empty tables (EXPLAIN (TYPE VALIDATE)), without loading data or executing.

Use it when adding an engine or a new version to see which canonical queries need an
override before spending compute on a real run.
"""

from __future__ import annotations

import re

import yaml

from . import benchmarks, runconfig, stack
from .engines import get as get_engine
from .util import log


def check(benchmark: str, target_spec: str, engine_name: str = "trino", sf: str = "1",
          queries: list[str] | None = None, access_control: str | None = None) -> list[dict]:
    """With `access_control` (an access control profile) the engine runs with it and the queries that need it are
    planned as their users, so row filters and column masks are part of the planned query."""
    bench = benchmarks.load(benchmark)
    mode = runconfig.access_control_mode(access_control)
    schema_def = yaml.safe_load((bench.dir / "schema.yaml").read_text())["tables"]
    stack.ensure_up()
    engine = get_engine(engine_name)
    target = engine.resolve(target_spec)
    running = engine.start(target, bench.overrides, {"memory": "2g", "cpus": 1}, label="sqlcheck",
                           access_control=runconfig.access_settings(bench, mode))
    schema = f"{bench.name}_empty"
    out = []
    try:
        s = running.session(schema, dict(bench.overrides.get("session") or {}))
        s.execute(f"CREATE SCHEMA IF NOT EXISTS iceberg.{schema}")
        for table, cols in schema_def.items():
            s.execute(f"CREATE TABLE IF NOT EXISTS iceberg.{schema}.{table} ("
                      + ", ".join(f"{c} {t}" for c, t in cols) + ")")
        empty = bench.generator.get("empty_tables")
        if empty:
            from .dataset import _empty_columns

            cols = ", ".join(f"{c} {t}" for c, t in _empty_columns(bench, int(empty["columns"])))
            for i in range(1, int(empty["count"]) + 1):
                s.execute(f"CREATE TABLE IF NOT EXISTS iceberg.{schema}.{empty['prefix']}{i:04d} ({cols})")
        props = dict(bench.overrides.get("session") or {})
        users = {None: s}
        for qid in queries or bench.queries_for(runconfig.access_family(mode)):
            q = bench.query(qid, sf, engine_name)
            if q.user not in users:
                users[q.user] = running.session(schema, props, q.user)
            qs = users[q.user]
            res = {"query": qid, "override": q.override["file"] if q.override else None, "status": "ok"}
            try:
                for stmt in q.statements:
                    if re.match(r"^\s*(with|select|\()", stmt, re.IGNORECASE):
                        qs.execute(f"EXPLAIN (TYPE VALIDATE) {stmt}")
                    else:
                        qs.execute(stmt)
            except Exception as e:  # noqa: BLE001
                res.update(status="error", error=str(e)[:400])
            out.append(res)
        for x in users.values():
            x.close()
    finally:
        running.stop()
    bad = [r for r in out if r["status"] != "ok"]
    log.info("%s on %s %s: %d/%d queries plan successfully", bench.name, engine_name, target.version,
             len(out) - len(bad), len(out))
    return out
