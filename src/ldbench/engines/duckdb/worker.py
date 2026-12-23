"""The process that runs DuckDB (started by __init__.py as `python -I -S worker.py <directory with the package>`).

It reads one JSON request per line from stdin and answers each with one JSON line, except `cancel`. It imports only
the standard library and the DuckDB of that directory, never ldbench. It ends when stdin closes, so it never
outlives the harness."""

from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import queue
import sys
import threading
import time

# Statistics that mean the same as a Trino statistic get its name; {name: (factor, metrics that are added up)}.
# DuckDB counts the bytes it reads from storage, not those from its cache (Trino's physical_input_bytes has both).
# Its own `cpu_time` is left out (operator time, it includes waiting for storage), and so are the scanned rows
# (counted differently in 1.5 and 2.0) and, in 1.5, the peak memory (of the process so far, not of the query).
METRICS_1 = {"analysis_ms": (1000, ["planner"]),
             "planning_ms": (1000, ["cumulative_optimizer_timing", "physical_planner"]),
             "scan_bytes_read_storage": (1, ["total_bytes_read"])}
METRICS_2 = {"analysis_ms": (1000, ["planner.total_time"]),
             "planning_ms": (1000, ["optimizer.total_time", "physical_planner.total_time"]),
             "scan_bytes_read_storage": (1, ["io.total_bytes_read"]),
             "spilled_bytes": (1, ["system.total_bytes_spilled"]),
             "peak_buffer_memory_bytes": (1, ["system.peak_buffer_memory"])}


def quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def encode(cell, kind=None):
    """A value as JSON; {type: text or items} where JSON has no such type (decoded in __init__.py). `kind`: the DuckDB
    type, which tells a struct from a map (both are a dict)."""
    if cell is None or isinstance(cell, (bool, int, float, str)):
        return cell
    if isinstance(cell, decimal.Decimal):
        return {"decimal": str(cell)}
    for name, cls in (("datetime", dt.datetime), ("date", dt.date), ("time", dt.time)):   # a datetime is a date too
        if isinstance(cell, cls):
            return {name: cell.isoformat()}
    if isinstance(cell, dt.timedelta):
        return {"interval": [cell.days, cell.seconds, cell.microseconds]}
    if isinstance(cell, bytes):
        return {"bytes": cell.hex()}
    name = getattr(kind, "id", None)
    parts = [t for _, t in kind.children] if name in ("list", "array", "struct", "map") else []
    if name in ("list", "array"):
        return {"list": [encode(c, parts[0]) for c in cell]}
    if name == "map":
        return {"map": [[encode(k, parts[0]), encode(v, parts[1])] for k, v in cell.items()]}
    if name in ("struct", "tuple"):
        cells = list(cell.values() if isinstance(cell, dict) else cell)
        return {"row": [encode(c, t) for c, t in zip(cells, parts or [None] * len(cells))]}
    return str(cell)


class Worker:
    def __init__(self) -> None:
        self.db = self.con = None
        self.metrics: dict = {}
        self.secret: str | None = None
        self.running: int | None = None     # id of the request that runs
        self.cancelled: int | None = None
        self.lock = threading.Lock()

    def start(self, m: dict) -> dict:
        """The limits come first: DuckDB's threads inherit the CPUs of this one."""
        if m.get("cpus"):
            for thread in os.listdir("/proc/self/task"):
                os.sched_setaffinity(int(thread), m["cpus"])
        with open("/proc/self/oom_score_adj", "w") as f:   # a machine out of memory ends DuckDB, not the harness
            f.write("1000")
        import duckdb

        # nothing is loaded that start() does not name, and nothing in the user's home directory is read
        self.db = duckdb.connect(config={
            "autoinstall_known_extensions": "false", "autoload_known_extensions": "false",
            "allow_community_extensions": "false", "allow_persistent_secrets": "false",
            "temp_directory": m["temp_directory"]})
        for path in m.get("extensions") or []:
            self.db.execute(f"LOAD {quote(path)}")   # DuckDB checks the signature
        known = {r[0] for r in self.db.execute("SELECT name FROM duckdb_settings()").fetchall()}
        self.metrics = METRICS_2 if "tracked_metrics" in known else METRICS_1
        for name, value in (m.get("defaults") or {}).items():
            if name in known:   # 1.5 has no async_threads
                self.db.execute(f"SET {name} = {quote(value)}")
        for name, value in (m.get("settings") or {}).items():
            self.db.execute(f"SET {name} = {quote(value)}")
        if m.get("catalog"):
            self._attach(**m["catalog"])
        version, commit = self.db.execute("SELECT library_version, source_id FROM pragma_version()").fetchone()
        info = {
            "version": version.removeprefix("v"), "commit": commit, "package": duckdb.__file__,
            "platform": self.db.execute("SELECT platform FROM pragma_platform()").fetchone()[0],
            "extensions": dict(self.db.execute(
                "SELECT extension_name, extension_version FROM duckdb_extensions() "
                "WHERE loaded AND install_mode <> 'STATICALLY_LINKED' ORDER BY 1").fetchall()),
            "settings": {r[0]: r[1] for r in self.db.execute(
                "SELECT name, value FROM duckdb_settings() ORDER BY 1").fetchall() if r[0] in (m.get("report") or [])}}
        # from here on it reaches only the catalog, the bucket and the spill directory: no other file or address and
        # no extension, whatever the SQL says; DuckDB does not let a statement turn this back
        self.db.execute(f"SET allowed_directories = [{', '.join(map(quote, m.get('allowed') or []))}]")
        self.db.execute("SET enable_external_access = false")
        return info

    def _attach(self, uri: str, s3_endpoint: str, access_key: str, secret_key: str, region: str) -> None:
        self.secret = secret_key
        scheme, _, host = s3_endpoint.partition("://")
        if scheme == "https":
            self.db.execute("SET enable_server_cert_verification = true")   # off by default
        try:
            self.db.execute(f"CREATE SECRET ldbench (TYPE s3, KEY_ID {quote(access_key)}, SECRET {quote(secret_key)}, "
                            f"REGION {quote(region)}, ENDPOINT {quote(host)}, URL_STYLE 'path', "
                            f"USE_SSL {str(scheme == 'https').lower()})")
        except Exception:  # noqa: BLE001 - DuckDB's errors quote the statement
            raise RuntimeError("DuckDB did not accept the storage credentials") from None
        self.db.execute(f"ATTACH '' AS iceberg (TYPE iceberg, ENDPOINT {quote(uri)}, AUTHORIZATION_TYPE 'none', "
                        "ACCESS_DELEGATION_MODE 'none', READ_ONLY)")

    def open(self, m: dict) -> dict:
        self.close(m)
        self.con = self.db.cursor()
        # views that a query creates go to the empty in-memory database; the tables come from the read-only catalog
        path = "memory.main" + (f",iceberg.{identifier(m['schema'])}" if m.get("schema") else "")
        self.con.execute(f"SET search_path = {quote(path)}")
        self.con.execute("SET enable_profiling = 'no_output'")
        used = [x for _, names in self.metrics.values() for x in names]
        if self.metrics is METRICS_2:
            self.con.execute("SET tracked_metrics = [" + ", ".join(map(quote, used)) + "]")
        else:
            self.con.execute("SET custom_profiling_settings = "
                             + quote(json.dumps({x.upper(): "true" for x in used})))
        return {}

    def close(self, m: dict) -> dict:
        if self.con is not None:
            self.con.close()
            self.con = None
        return {}

    def execute(self, m: dict) -> dict:
        cpu, started = time.process_time(), time.perf_counter()
        cur = self.con.execute(m["sql"])
        if m["fetch"]:
            rows = cur.fetchall()
            count = len(rows)
        else:
            rows, count = None, 0
            while batch := cur.fetchmany(10_000):
                count += len(batch)
        wall, cpu = time.perf_counter() - started, time.process_time() - cpu
        columns = cur.description or []
        return {"wall_ms": wall * 1000, "columns": [c[0] for c in columns], "row_count": count,
                "rows": rows and [[encode(v, c[1]) for v, c in zip(r, columns)] for r in rows],
                "stats": {**self._stats(), "process_cpu_ms": cpu * 1000}}

    def _stats(self) -> dict:
        """What DuckDB reports for the last statement; a metric it does not report is left out, never 0."""
        try:
            info = json.loads(self.con.get_profiling_information(format="json"))
        except Exception:  # noqa: BLE001 - statistics never fail a query
            return {}
        out = {}
        for name, (factor, parts) in self.metrics.items():
            values = []
            for part in parts:
                value = info
                for key in part.split("."):
                    value = value.get(key) if isinstance(value, dict) else None
                values.append(value)
            if all(isinstance(v, (int, float)) for v in values):
                out[name] = sum(values) * factor
        if out.get("spilled_bytes"):
            out.pop("scan_bytes_read_storage", None)   # DuckDB 2.0 also counts what it reads back from its spill files
        return out

    def explain(self, m: dict) -> dict:
        return {"text": "\n".join(r[-1] for r in self.con.execute("EXPLAIN " + m["sql"]).fetchall())}

    def interrupt(self, statement: int) -> None:
        """An interrupt that arrives before the statement really runs is lost, so repeat it until it ended."""
        while True:
            with self.lock:   # never reaches the statement after this one
                if self.running != statement:
                    return
                if self.con is not None:
                    self.con.interrupt()
            time.sleep(0.05)

    def answer(self, m: dict) -> dict:
        try:
            out = {"ok": True, **getattr(self, m["op"])(m)}
        except Exception as e:  # noqa: BLE001 - the error is the answer
            out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if self.secret:
                out["error"] = out["error"].replace(self.secret, "***")
        with self.lock:
            self.running = None
        return {"ok": False, "error": "the statement was cancelled"} if self.cancelled == m["id"] else out


def main() -> None:
    sys.path.insert(0, sys.argv[1])
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)   # whatever a library prints goes to the log, not between the answers
    worker, requests = Worker(), queue.SimpleQueue()

    def serve() -> None:
        while True:
            out.write(json.dumps(worker.answer(requests.get())) + "\n")
            out.flush()

    threading.Thread(target=serve, daemon=True).start()
    for line in sys.stdin:
        m = json.loads(line)
        if m["op"] == "cancel":
            if worker.running == m["id"] != worker.cancelled:
                worker.cancelled = m["id"]
                threading.Thread(target=worker.interrupt, args=(m["id"],), daemon=True).start()
        elif m["op"] in ("start", "open", "close", "execute", "explain"):
            worker.running = m["id"]
            requests.put(m)
    os._exit(0)   # also while a statement runs


if __name__ == "__main__":
    main()
