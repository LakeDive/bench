"""Cheap SQL compatibility check: plan every query of a benchmark on a target engine against empty tables,
without loading data or executing: EXPLAIN (TYPE VALIDATE) on Trino, the capability `explain` of any other
engine. Trino creates the tables, also for the others.

Use it when adding an engine or a new version to see which canonical queries need an
override before spending compute on a real run.
"""

from __future__ import annotations

from contextlib import contextmanager

import yaml

from . import benchmarks, dataset, runconfig, stack
from .engines import get as get_engine
from .engines import need
from .runner import RETURNS_ROWS
from .util import log


@contextmanager
def _running(engine, target, bench: benchmarks.Benchmark, mode: str | None = None):
    running = engine.start(target, bench.engine_overrides(engine.name), {"memory": "2g", "cpus": 1},
                           label="sqlcheck", access_control=runconfig.access_settings(bench, mode, engine.name))
    try:
        yield running
    finally:
        running.stop()


def _create_tables(s, bench: benchmarks.Benchmark, schema: str) -> None:
    s.execute(f"CREATE SCHEMA IF NOT EXISTS iceberg.{schema}")
    for table, cols in yaml.safe_load((bench.dir / "schema.yaml").read_text())["tables"].items():
        s.execute(f"CREATE TABLE IF NOT EXISTS iceberg.{schema}.{table} ("
                  + ", ".join(f"{c} {t}" for c, t in cols) + ")")
    empty = bench.generator.get("empty_tables")
    if empty:
        cols = ", ".join(f"{c} {t}" for c, t in dataset._empty_columns(bench, int(empty["columns"])))
        for i in range(1, int(empty["count"]) + 1):
            s.execute(f"CREATE TABLE IF NOT EXISTS iceberg.{schema}.{empty['prefix']}{i:04d} ({cols})")


def check(benchmark: str, target_spec: str, engine_name: str = "trino", sf: str = "1",
          queries: list[str] | None = None, access_control: str | None = None) -> list[dict]:
    """With `access_control` (an access control profile) the engine runs with it and the queries that need it are
    planned as their users, so row filters and column masks are part of the planned query."""
    bench = benchmarks.load(benchmark)
    mode = runconfig.access_control_mode(access_control)
    engine, trino = get_engine(engine_name), engine_name == "trino"
    if not trino:
        need("explain", "check-sql plans queries", {target_spec: engine_name})
        runconfig.check_access_control([mode], [engine_name])
        getattr(engine, "check_stack", lambda: None)()
    stack.ensure_up()
    target = engine.resolve(target_spec)
    schema = f"{bench.name}_empty"
    props = dict(bench.engine_overrides(engine_name).get("session") or {})
    if not trino:
        loader = get_engine("trino")
        with _running(loader, loader.resolve(dataset.DEFAULT_LOADER), bench) as running:
            s = running.session(schema, {})
            _create_tables(s, bench, schema)
            s.close()
        getattr(engine, "prepare_tables", lambda schemas: None)([schema])
    out = []
    with _running(engine, target, bench, mode) as running:
        users = {None: running.session(schema, props)}
        if trino:
            _create_tables(users[None], bench, schema)
        for qid in queries or bench.queries_for(runconfig.access_family(mode)):
            res = {"query": qid, "override": None, "status": "ok"}
            out.append(res)
            try:
                q = bench.query(qid, sf, engine_name)
                res["override"] = q.override["file"] if q.override else None
                if q.user not in users:
                    users[q.user] = running.session(schema, props, q.user)
                for stmt in q.statements:
                    if not RETURNS_ROWS.match(stmt):
                        users[q.user].execute(stmt)
                    elif trino:
                        users[q.user].execute(f"EXPLAIN (TYPE VALIDATE) {stmt}")
                    else:
                        users[q.user].explain(stmt)
            except benchmarks.NotSupported as e:
                res.update(status="not supported", error=str(e)[:400])
            except Exception as e:  # noqa: BLE001
                res.update(status="error", error=str(e)[:400])
        for x in users.values():
            x.close()
    ok, unsupported = (sum(r["status"] == s for r in out) for s in ("ok", "not supported"))
    log.info("%s on %s %s: %d/%d queries plan successfully%s", bench.name, engine_name, target.version, ok,
             len(out), f", {unsupported} are not supported" if unsupported else "")
    return out
