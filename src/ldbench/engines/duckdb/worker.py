"""What runs in the DuckDB process: the part of DuckDB in engines/_worker.py, which loads this file. It imports only the
standard library and the packages of the build.

All sessions share one database: the CPUs, the memory, the caches and the connection to the catalog. Each has a cursor
with its own search path and profile, and a schema of its own for the views that a query creates."""

from __future__ import annotations

import json
import re
import time

# Statistics that mean the same as a Trino statistic get its name; {name: (factor, metrics that are added up)}.
# DuckDB 1.x counts the bytes of data files that it reads from storage, not those from its cache (Trino's
# physical_input_bytes has both). 2.x also counts the answers of the catalog and what it reads back from its spill
# files, so its number is left out.
# Its own `cpu_time` is left out (operator time, it includes waiting for storage), and so are the scanned rows
# (counted differently in 1.5 and 2.0) and, in 1.5, the peak memory (of the process so far, not of the query).
METRICS_1 = {"analysis_ms": (1000, ["planner"]),
             "planning_ms": (1000, ["cumulative_optimizer_timing", "physical_planner"]),
             "scan_bytes_read_storage": (1, ["total_bytes_read"])}
METRICS_2 = {"analysis_ms": (1000, ["planner.total_time"]),
             "planning_ms": (1000, ["optimizer.total_time", "physical_planner.total_time"]),
             "spilled_bytes": (1, ["system.total_bytes_spilled"]),
             "peak_buffer_memory_bytes": (1, ["system.peak_buffer_memory"])}
WHOLE_PROCESS = ("peak_buffer_memory_bytes",)   # and process_cpu_ms: they count what other sessions do, too
# They change what all sessions share, or could: the settings are locked, but not those of the profile.
REFUSED = {"SET", "VARIABLE_SET", "PRAGMA", "ATTACH", "DETACH", "LOAD"}
# A view that goes to the schema of the session, because its name has no other one.
GAP = r"(?:\s|--[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/)*"   # only one way to match a text: this never gets slow
OWN_VIEW = re.compile(rf'{GAP}CREATE\s+(OR\s+REPLACE\s+)?(TEMP(ORARY)?\s+)?VIEW\s+(\w+|"[^"]+")\s*(\(|AS\b)',
                      re.IGNORECASE | re.DOTALL)
EXPLAINED = re.compile(rf"{GAP}EXPLAIN\b{GAP}(ANALY[SZ]E\b|\(\s*(ANALY[SZ]E|FORMAT)\b[^)]*\))?", re.IGNORECASE | re.DOTALL)
# Functions that change what all sessions share, and that a SELECT can call.
REFUSED_FUNCTIONS = re.compile(rf'\b((?:enable|disable)_\w+|truncate_duckdb_logs)"?{GAP}\(', re.IGNORECASE)
FIRST_ROWS = 2000
BATCH_ROWS = 10_000


def quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Worker:
    def __init__(self, sessions) -> None:
        self.sessions = sessions
        self.db = None
        self.metrics: dict = {}
        self.secrets: set[str] = set()
        self.storage: dict = {}

    def start(self, m: dict) -> dict:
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
            "version": version.removeprefix("v"), "commit": commit,
            "platform": self.db.execute("SELECT platform FROM pragma_platform()").fetchone()[0],
            "extensions": dict(self.db.execute(
                "SELECT extension_name, extension_version FROM duckdb_extensions() "
                "WHERE loaded AND install_mode <> 'STATICALLY_LINKED' ORDER BY 1").fetchall()),
            "settings": {r[0]: r[1] for r in self.db.execute(
                "SELECT name, value FROM duckdb_settings() ORDER BY 1").fetchall() if r[0] in (m.get("report") or [])}}
        self.db.execute("SELECT 1").to_arrow_reader().read_all()   # loads pyarrow, which takes a moment
        # from here on no statement reads a local file or loads an extension, and none can turn that back. It is no
        # sandbox: CREATE SECRET still reaches another address, and COPY writes to the bucket.
        self.db.execute(f"SET allowed_directories = [{', '.join(map(quote, m.get('allowed') or []))}]")
        self.db.execute("SET enable_external_access = false")
        # each session sets its profile later; a name that this version does not have is an error
        profile = "tracked_metrics" if self.metrics is METRICS_2 else "custom_profiling_settings"
        self.db.execute(f"SET allowed_configs = ['enable_profiling', '{profile}']")
        self.db.execute("SET lock_configuration = true")   # e.g. http_proxy
        return info

    def keys(self, m: dict) -> None:
        """A statement that runs keeps the keys that it started with, and fails when it outlives them."""
        self._use_keys(self.db.cursor(), **m, **self.storage, replace=True)

    def _use_keys(self, con, access_key: str, secret_key: str, s3_endpoint: str, region: str, path_style: bool,
                  session_token: str = "", replace: bool = False, **_) -> None:
        self.secrets |= {x for x in (secret_key, session_token, session_token and access_key) if x}
        scheme, _, host = s3_endpoint.rpartition("://")
        endpoint = f"ENDPOINT {quote(host)}, " if host else ""   # without one: AWS S3 in that region
        token = f"SESSION_TOKEN {quote(session_token)}, " if session_token else ""
        try:
            con.execute(f"CREATE {'OR REPLACE ' if replace else ''}SECRET ldbench (TYPE s3, KEY_ID {quote(access_key)}, "
                        f"SECRET {quote(secret_key)}, {token}REGION {quote(region)}, {endpoint}"
                        f"URL_STYLE {quote('path' if path_style else 'vhost')}, USE_SSL {str(scheme != 'http').lower()})")
        except Exception:  # noqa: BLE001 - DuckDB's errors quote the statement
            raise RuntimeError("DuckDB did not accept the storage credentials") from None

    def _attach(self, uri: str, **storage) -> None:
        self.storage = {k: storage[k] for k in ("s3_endpoint", "region", "path_style")}
        self.db.execute("SET enable_server_cert_verification = true")   # off by default
        self._use_keys(self.db, **storage)
        self.db.execute(f"ATTACH '' AS iceberg (TYPE iceberg, ENDPOINT {quote(uri)}, AUTHORIZATION_TYPE 'none', "
                        "ACCESS_DELEGATION_MODE 'none', READ_ONLY)")

    def open(self, m: dict) -> Session:
        return Session(self, m["session"], m.get("schema"))


class Session:
    def __init__(self, worker: Worker, key: int, schema: str | None):
        self.metrics, self.sessions = worker.metrics, worker.sessions
        self.con = worker.db.cursor()
        self.own = f"memory.session_{key}"
        self.clean = True
        self.con.execute(f"CREATE SCHEMA IF NOT EXISTS {self.own}")   # it exists when an open was cancelled
        path = self.own + (f",iceberg.{identifier(schema)}" if schema else "")
        self.con.execute(f"SET search_path = {quote(path)}")
        self.con.execute("SET enable_profiling = 'no_output'")
        used = [x for _, names in self.metrics.values() for x in names]
        if self.metrics is METRICS_2:
            self.con.execute("SET tracked_metrics = [" + ", ".join(map(quote, used)) + "]")
        else:
            self.con.execute("SET custom_profiling_settings = "
                             + quote(json.dumps({x.upper(): "true" for x in used})))

    def close(self) -> dict:
        self.con.execute(f"DROP SCHEMA {self.own} CASCADE")
        self.con.close()
        return {"clean": self.clean}

    def interrupt(self) -> None:
        self.con.interrupt()

    def _check(self, sql: str) -> None:
        if found := REFUSED_FUNCTIONS.search(sql):
            raise RuntimeError(f"the function {found[1]} is not allowed: it changes what all sessions share")
        for statement in self.con.extract_statements(sql):
            kind = statement.type.name
            if kind in REFUSED:
                raise RuntimeError(f"statements of the type {kind} are not allowed: all sessions share the settings, "
                                   "the extensions and the databases")
            if kind == "EXPLAIN" and {x.type.name for x in self.con.extract_statements(
                    EXPLAINED.sub("", statement.query, count=1))} != {"SELECT"}:   # with ANALYZE it runs
                raise RuntimeError("EXPLAIN is only allowed for a SELECT")
            if kind not in ("SELECT", "EXPLAIN", "DROP") and not OWN_VIEW.match(statement.query):
                self.clean = False

    def execute(self, m: dict) -> dict:
        self._check(m["sql"])
        alone = self.sessions.alone()
        cpu, started = time.process_time(), time.perf_counter()
        try:
            cur = self.con.execute(m["sql"])
            stream = m.get("stream")
            rows = cur.fetchall() if m["fetch"] and not stream else None
            count = self._send(cur, stream, m["fetch"]) if stream else len(rows) if m["fetch"] else self._count(cur)
        except Exception as e:
            if type(e).__name__ == "OutOfMemoryException" and not self._still(alone):
                e.error_kind = "rejected"   # the others have the memory
            raise
        wall, cpu = time.perf_counter() - started, time.process_time() - cpu
        columns = cur.description or []
        stats = {**self._stats(), "process_cpu_ms": cpu * 1000}
        if not self._still(alone):
            stats = {k: v for k, v in stats.items() if k not in (*WHOLE_PROCESS, "process_cpu_ms")}
        return {"wall_ms": wall * 1000, "columns": [c[0] for c in columns], "kinds": [c[1] for c in columns],
                "row_count": count, "rows": rows, "stats": stats}

    def _still(self, alone: int | None) -> bool:
        return alone is not None and alone == self.sessions.alone()

    def _count(self, cur) -> int:
        """Reads all rows as Arrow batches: Python values would hold Python's lock, and the sessions would wait for each
        other. DuckDB 2 copies the rows for that and then has no statistics, so there a short result, as most are, is
        read as Python values. (1.5 would lose rows between the two ways.)"""
        count = 0
        if self.metrics is METRICS_2:
            count = len(cur.fetchmany(FIRST_ROWS))
            if count < FIRST_ROWS:
                return count
        return count + sum(batch.num_rows for batch in cur.to_arrow_reader(BATCH_ROWS))

    def _send(self, cur, stream, values: bool) -> int:
        """Like fetchall() and _count(), but the rows go to a client on another machine."""
        kinds, count = [c[1] for c in cur.description or []], 0
        if values or self.metrics is METRICS_2:
            while rows := cur.fetchmany(FIRST_ROWS):
                stream.values(rows, kinds)
                count += len(rows)
                if not values:
                    break
        if not values and (count == FIRST_ROWS or self.metrics is METRICS_1):
            for batch in cur.to_arrow_reader(BATCH_ROWS):
                stream.arrow(batch)
                count += batch.num_rows
        stream.end()
        return count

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
        return out

    def explain(self, m: dict) -> dict:
        self._check(m["sql"])
        return {"text": "\n".join(r[-1] for r in self.con.execute("EXPLAIN " + m["sql"]).fetchall())}
