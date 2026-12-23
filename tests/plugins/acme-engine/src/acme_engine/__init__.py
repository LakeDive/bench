"""A fake engine: single node, in this process, no HTTP, with canned answers. The target says how it behaves:
`latest` keeps every promise, `broken-<what>` breaks one."""

import datetime
import threading
import time
from decimal import Decimal
from pathlib import Path

from ldbench.engines.base import ResolvedTarget, StatementResult

TYPED = (7, Decimal("12.34"), 1.5, "x", datetime.date(2020, 2, 29), True, None)
TYPED_COLUMNS = ["an_int", "a_decimal", "a_double", "a_string", "a_date", "a_bool", "a_null"]


class Session:
    def __init__(self, running, schema, properties):
        self.running, self.schema, self.properties = running, schema, properties
        self.cancelled = threading.Event()
        self.busy = False
        self.dead = False

    def execute(self, sql, fetch=True):
        spec, t0 = self.running.target.spec, time.perf_counter()
        if self.running.stopped or self.dead:
            raise RuntimeError("connection closed")
        self.running.statements.append(sql)
        columns = ["x"]
        if "ldbench_no_such_table" in sql:
            if spec == "broken-error":
                return StatementResult([], columns, None, 1.0, {})
            self.dead = spec == "broken-session"
            raise RuntimeError("no such table")
        if "d12" in sql or "sleep" in sql:
            self.cancelled.clear()
            self.busy = True
            done = self.cancelled.wait(0 if spec == "broken-slow" else 30)
            self.busy = False
            if done:
                raise RuntimeError("interrupted")
            rows = [(0,)]
        elif "an_int" in sql:
            rows, columns = [TYPED], TYPED_COLUMNS
            if spec == "broken-types":
                rows = [tuple(None if c is None else str(c) for c in TYPED)]
        elif "VALUES" in sql:
            rows = [(1,), (2,), (3,)]
        else:
            rows, columns = self.running.answer(sql)
        wall = (time.perf_counter() - t0) * 1000 + 0.01
        return StatementResult(rows if fetch else None, columns, None, wall, {"planning_ms": 0.5}, len(rows))

    def query_profile(self, sql):
        """A single node without stages: one operator, and most of the format is not reported."""
        spec, result = self.running.target.spec, self.execute(sql)
        if spec == "broken-profile":
            return {"wall_ms": "fast"}
        time_ms = {"scheduled_ms": 0.004, "cpu_ms": 0.003}
        name = "ldbench-secret" if spec == "broken-profile-secret" else "SCAN"
        return {
            "engine": {"version": "1.2.3"}, "wall_ms": result.wall_ms, "phases_ms": {"planning": 0.005},
            "rows_out": 7 if spec == "broken-profile-rows" else result.row_count,
            "stages": [{"id": "main", "time": {"units": 1, "total_ms": 0.004, **time_ms}}],
            "operators": [{"id": "0", "stage": "main", "name": name, "kind": "scan", "time": time_ms,
                           "scan": {"table": "t", "io": {"input_rows": 3}}}],
        }

    def cancel(self):
        if self.busy and self.running.target.spec != "broken-cancel":
            self.cancelled.set()

    def close(self):
        pass


class Running:
    def __init__(self, target, overrides):
        self.target = target
        self.effective_config = {"settings": dict(overrides.get("config") or {}), "client": "in-process"}
        if target.spec == "broken-secret":
            self.effective_config["settings"]["s3.key"] = "ldbench-secret"
        self.statements = []
        self.stopped = False

    def answer(self, sql):
        return [("a", 0.12500001)], ["name", "value"]

    def session(self, schema, session_properties, user=None):
        return Session(self, schema, session_properties)

    def stop(self):
        self.stopped = self.target.spec != "broken-stop"


class Acme:
    name = "acme"
    sql_dialect = "duckdb"
    capabilities = frozenset({"query_profile"})
    overrides_dir = Path(__file__).parent / "overrides"
    resolving = 0

    def resolve(self, spec):
        if spec == "no-such-version":
            raise ValueError("no such version")
        if spec == "image:broken-threads":   # two calls at once give another build than one
            self.resolving += 1
            time.sleep(0.2)
            version = f"1.2.{self.resolving}"
            self.resolving -= 1
            return ResolvedTarget(self.name, spec, None, version, None)
        return ResolvedTarget(self.name, spec, None, "1.2.3", None, {"kind": "package"})

    def start(self, target, overrides, resources, *, cluster=None, catalogs=("iceberg",), label="run",
              access_control=None):
        if (cluster or {}).get("workers"):
            raise ValueError("acme is a single node")
        return Running(target, overrides)


ENGINE = Acme()
