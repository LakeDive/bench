"""Replay a time window of real queries from a Trino audit table, at their original arrival times.

On-prem only: the audit table, the production catalogs and the credentials are on the user's network, so replay
runs from the CLI and self-hosted runners, never from shared (hosted) requests (request.py rejects it).

Source: a table in a Trino catalog written by an event listener that normalizes query events. The column mapping
is a format preset (`lakedive-events`, below) or `columns:` in the replay section; required columns are checked
with DESCRIBE before anything is read. Rows are de-duplicated by query id (one row per query).

Read-only, in three layers:

1. the source query keeps only query types SELECT / EXPLAIN / DESCRIBE without an output table;
2. every statement is checked again here (`read_only_problem`): SELECT, WITH, VALUES, TABLE, SHOW, DESCRIBE and
   EXPLAIN of those; no EXPLAIN ANALYZE of a write, no CALL / SET / USE / DDL / DML, no pass-through table
   functions (`TABLE(x.system.query(...))`), no EXECUTE (the prepared text is not in the table);
3. recommended: a read-only service account.

Every query left out is counted by reason. Identity: `impersonate` logs in as the service account and runs each
query as its original user (context_user), with its source, client tags, catalog, schema, time zone and client
info, so resource groups and access control (OPA) see the original identity; a pre-flight checks every user
first. `single-user` runs everything as the service account. `source_from` and `client_tags_from` (`audit`, the
default, or `ignore`) choose separately whether the original source and client tags are sent or left to the
client's defaults, e.g. to see how the cluster's resource group selectors treat queries without them. Each
replayed query gets the client tag
`ldbench-replay=<run_id>`, and rows with that tag (and harness sources `ldbench*`) are left out of later sources.

The window is at most one hour and speed at least 1, so one level never runs longer than an hour plus the drain.
Levels: every speed x multiplier (a multiplier k sends every query k times, copies shifted by a seeded jitter).
"""

from __future__ import annotations

import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

from . import benchmarks, live, load, login, progress, runconfig, sqlgroups, stats, timeuse
from .engines.trino import Identity
from .masking import mask_tree
from .stack import mask_secrets
from .util import log, sha256_text, stable_hash

MAX_WINDOW = timedelta(hours=1)
READ_TYPES = ("SELECT", "EXPLAIN", "DESCRIBE")
REPLAY_TAG = "ldbench-replay"
CLIENT_MODES = ("audit", "ignore")   # where the source and the client tags of a replayed query come from
_READ_START = {"SELECT", "WITH", "VALUES", "TABLE", "SHOW", "DESCRIBE", "EXPLAIN"}
_PASS_THROUGH = re.compile(r"\btable\s*\(\s*[\w.]*\b(query|raw_query)\s*\(", re.IGNORECASE)
_WRITE_NODES = tuple(getattr(exp, n) for n in ("Insert", "Create", "Delete", "Update", "Merge", "Drop", "Alter",
                                               "Command", "TruncateTable", "Set", "Use") if hasattr(exp, n))

FORMATS: dict[str, dict] = {
    # an event listener that flattens Trino's QueryCompletedEvent (context_*, metadata_*, statistics_*, ...)
    "lakedive-events": {
        "time_unit": "s",   # statistics_* durations (Jackson writes java.time.Duration as decimal seconds)
        "required": {"query_id": "metadata_queryid", "create_time": "createtime", "query": "metadata_query",
                     "user": "context_user", "query_type": "context_querytype", "state": "metadata_querystate"},
        "optional": {
            "end_time": "endtime", "trinoname": "trinoname",
            "server_address": "context_serveraddress", "environment": "context_environment",
            "server_version": "context_serverversion", "principal": "context_principal",
            "source": "context_source", "catalog": "context_catalog", "schema": "context_schema_",
            "timezone": "context_timezone", "client_info": "context_clientinfo", "client_tags": "context_clienttags",
            "resource_group": "context_resourcegroupid", "output_table": "iometadata_output_table",
            "wall_time": "statistics_walltime", "cpu_time": "statistics_cputime",
            "queued_time": "statistics_queuedtime", "peak_memory": "statistics_peakusermemorybytes",
            "input_bytes": "statistics_physicalinputbytes", "output_rows": "statistics_outputrows",
            "spilled_bytes": "statistics_spilledbytes", "error_name": "failureinfo_errorcode_name",
            "error_type": "failureinfo_errorcode_type",
            # what the original executions read and where their time went, to compare with the replay
            "input_rows": "statistics_physicalinputrows", "net_bytes": "statistics_internalnetworkbytes",
            "out_bytes": "statistics_outputbytes", "read_time": "statistics_physicalinputreadtime",
            "analysis_time": "statistics_analysistime", "planning_time": "statistics_planningtime",
            "execution_time": "statistics_executiontime", "resource_waiting_time": "statistics_resourcewaitingtime",
            # ioMetadata.inputs as JSON: per table catalogName, schema, table, physicalInputBytes / Rows and the
            # connector's metrics (Iceberg: bytesReadFromCache, bytesReadExternally)
            "inputs": "iometadata_inputs",
        },
    },
}
ARRAY_FIELDS = {"client_tags", "resource_group"}
# filters: name in the replay section -> field of the mapping
FILTERS = {"users": "user", "sources": "source", "query_types": "query_type", "states": "state",
           "error_types": "error_type", "error_names": "error_name", "catalogs": "catalog",
           "trinonames": "trinoname", "server_addresses": "server_address", "environments": "environment",
           "client_tags": "client_tags", "resource_groups": "resource_group"}


class ReplayError(ValueError):
    pass


def parse_filters(text: str | None) -> dict:
    """Filters written as text (issue forms, workflow inputs, CLI): entries separated by new lines or `;`, each
    `field=v1,v2` (include), `!field=v1,v2` or `field!=v1,v2` (exclude) or `min_wall_time=1s`; a value starting
    with `^` or `re:` is a regex. E.g. `sources=superset,tableau; !users=svc_backup; states=FINISHED`."""
    out: dict[str, Any] = {}
    for raw in re.split(r"[\n;]+", text or ""):
        item = raw.strip()
        if not item or item.startswith("#") or item == "_No response_":
            continue
        neg = item.startswith("!")
        item = item.lstrip("!").strip()
        m = re.match(r"^([a-z_]+)\s*(!?=)\s*(.*)$", item)
        if not m:
            raise ReplayError(f"replay filter `{raw.strip()[:80]}` is not `field=values` or `!field=values`")
        name, op, values = m.group(1), m.group(2), m.group(3).strip()
        if name == "min_wall_time":
            out["min_wall_time"] = values
            continue
        if name not in FILTERS:
            raise ReplayError(f"unknown replay filter `{name}`; known: {', '.join(sorted(FILTERS))}, min_wall_time")
        mode = "exclude" if neg or op == "!=" else "include"
        vals = [v.strip() for v in values.split(",") if v.strip()]
        cur = out.setdefault(name, {})
        cur.setdefault(mode, []).extend(vals)
    return out


def filters_text(filters: dict | None) -> str:
    """The text form of a filters dict (for request descriptions)."""
    parts = []
    for name, v in (filters or {}).items():
        if name == "min_wall_time":
            parts.append(f"min_wall_time={v}")
            continue
        v = v if isinstance(v, dict) else {"include": v}
        for mode in ("include", "exclude"):
            vals = v.get(mode) or []
            vals = vals if isinstance(vals, list) else [vals]
            if vals:
                parts.append(("!" if mode == "exclude" else "") + f"{name}={','.join(map(str, vals))}")
    return "; ".join(parts)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table_name(name: str) -> str:
    parts = name.split(".")
    if len(parts) != 3 or not all(re.fullmatch(r"[A-Za-z0-9_$-]+", p) for p in parts):
        raise ReplayError(f"source table must be catalog.schema.table, not {name!r}")
    return ".".join(_quote(p) for p in parts)


def parse_time(v: Any) -> datetime:
    if isinstance(v, datetime):
        d = v
    else:
        s = str(v).strip().replace(" ", "T")
        d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _levels(v: Any, kind: type, lo: float, hi: float, what: str) -> list:
    vals = v if isinstance(v, list) else [x for x in str(v if v is not None else 1).split(",") if x.strip()]
    out = sorted({kind(x) for x in vals})
    if not out or any(x < lo or x > hi for x in out):
        raise ReplayError(f"{what} must be between {lo} and {hi}, not {vals}")
    return out


# ---------------------------------------------------------------- read-only check
def _pass_through_in_tree(sql: str) -> bool:
    """Any call of a function named query / raw_query (JDBC connectors' pass-through table functions)."""
    try:
        trees = sqlglot.parse(sql, read="trino")
    except Exception:  # noqa: BLE001
        return False
    for t in trees:
        for n in (t.walk() if t is not None else []):
            if isinstance(n, (exp.Anonymous, exp.Func)) and str(getattr(n, "name", "") or "").lower() in (
                    "query", "raw_query"):
                return True
    return False


def read_only_problem(sql: str) -> str | None:
    """None if the statement only reads, else the reason it is not replayed."""
    s = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.DOTALL).strip().lstrip("(").strip()
    if not s:
        return "empty"
    word = re.match(r"[A-Za-z]+", s)
    kw = word.group(0).upper() if word else ""
    if kw == "EXECUTE":
        return "prepared statement (EXECUTE)"
    if kw not in _READ_START:
        return f"not read-only ({kw or '?'})"
    # quoted or spaced names (TABLE(pg . system . "query"(...))) must not hide a pass-through function
    flat = re.sub(r"\s*\.\s*", ".", re.sub(r'["`]', "", s))
    if _PASS_THROUGH.search(flat) or _pass_through_in_tree(s):
        return "pass-through table function"
    if kw == "EXPLAIN":
        inner = re.sub(r"^EXPLAIN\s+(ANALYZE\s+(VERBOSE\s+)?)?(\([^)]*\)\s*)?", "", s, flags=re.IGNORECASE)
        if inner == s:
            return "not read-only (EXPLAIN)"
        problem = read_only_problem(inner)
        return f"EXPLAIN of: {problem}" if problem else None
    if kw in ("SHOW", "DESCRIBE"):
        return None
    try:
        trees = [t for t in sqlglot.parse(s, read="trino") if t is not None]
    except Exception:  # noqa: BLE001 - Trino ran it; sqlglot may not know every syntax: the keyword check stands
        return None
    if len(trees) > 1:
        return "several statements"
    for t in trees:
        bad = next((n for n in t.walk() if isinstance(n, _WRITE_NODES)), None)
        if bad is not None:
            return f"not read-only ({type(bad).__name__.upper()})"
    return None


# ---------------------------------------------------------------- spec
@dataclass
class ReplaySpec:
    table: str
    start: datetime
    end: datetime
    columns: dict[str, str]
    time_unit: float               # seconds per unit of the statistics_* durations
    filters: dict[str, Any]
    min_wall_time: float | None
    speeds: list[float]
    multipliers: list[int]
    copy_jitter: float
    identity: str
    strict_identity: bool
    source_from: str               # audit: the source of the original query; ignore: the client's default
    client_tags_from: str          # audit: the original client tags; ignore: only the replay tag
    drain_timeout: float
    store_sql: str
    seed: int
    max_in_flight: int
    max_queries: int
    include_harness: bool
    source_cluster: dict | None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> ReplaySpec:
        src = d.get("source") or {}
        if isinstance(src, str):
            src = {"table": src}
        if isinstance(src.get("cluster"), dict):
            login.check({"type": "external", **src["cluster"]}, "replay.source.cluster")
        fmt = FORMATS.get(src.get("format", "lakedive-events"))
        if fmt is None:
            raise ReplayError(f"unknown source format {src.get('format')!r}; known: {', '.join(FORMATS)}")
        columns = {**fmt["required"], **fmt["optional"], **(src.get("columns") or {})}
        for k, v in columns.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(v)):
                raise ReplayError(f"column of {k} is not a plain column name: {v!r}")
        start, end = parse_time(d.get("from")), parse_time(d.get("to"))
        if end <= start:
            raise ReplayError("`to` must be after `from`")
        if end - start > MAX_WINDOW:
            raise ReplayError(f"a replay window is at most 1 hour, not {end - start}")
        unit = {"s": 1.0, "ms": 0.001}.get(str(src.get("time_unit", fmt["time_unit"])))
        if unit is None:
            raise ReplayError("source.time_unit must be s or ms")
        filters = d.get("filters") or {}
        filters = parse_filters(filters) if isinstance(filters, str) else dict(filters)
        unknown = set(filters) - set(FILTERS) - {"min_wall_time"}
        if unknown:
            raise ReplayError(f"unknown filters {sorted(unknown)}; known: {sorted(FILTERS)} and min_wall_time")
        for name, v in filters.items():
            if name == "min_wall_time":
                continue
            for mode, vals in (v if isinstance(v, dict) else {"include": v}).items():
                if mode not in ("include", "exclude"):
                    raise ReplayError(f"filter {name}: use include / exclude, not {mode}")
                for x in (vals if isinstance(vals, list) else [vals]):
                    if len(str(x)) > 200:
                        raise ReplayError(f"filter {name}: a value is longer than 200 characters")
                    if str(x).startswith(("^", "re:")):
                        try:
                            re.compile(str(x).removeprefix("re:"))
                        except re.error as e:
                            raise ReplayError(f"filter {name}: {x!r} is not a valid regex: {e}") from e
        qt = filters.get("query_types")
        if qt is not None:
            if isinstance(qt, dict):   # include only: an exclude list is turned into the read types it leaves
                inc = qt.get("include") or list(READ_TYPES)
                exc = {str(x).upper() for x in (qt.get("exclude") or [])}
                qt = [x for x in (inc if isinstance(inc, list) else [inc]) if str(x).upper() not in exc]
            types = [str(x).upper() for x in (qt if isinstance(qt, list) else [qt])]
            if set(types) - set(READ_TYPES):
                raise ReplayError(f"query_types can only narrow {list(READ_TYPES)}: {types} would write")
            filters["query_types"] = types
        identity = str(d.get("identity", "impersonate"))
        if identity not in ("impersonate", "single-user"):
            raise ReplayError("identity must be impersonate or single-user")
        source_from, client_tags_from = (str(d.get(k, "audit")) for k in ("source_from", "client_tags_from"))
        for k, v in (("source_from", source_from), ("client_tags_from", client_tags_from)):
            if v not in CLIENT_MODES:
                raise ReplayError(f"{k} must be audit or ignore")
        store = str(d.get("store_sql", "hash"))
        if store not in ("none", "hash", "text"):
            raise ReplayError("store_sql must be none, hash or text")
        from .telemetry import seconds

        return cls(table=str(src.get("table") or ""), start=start, end=end, columns=columns, time_unit=unit,
                   filters={k: v for k, v in filters.items() if k != "min_wall_time"},
                   min_wall_time=seconds(filters["min_wall_time"]) if filters.get("min_wall_time") else None,
                   speeds=_levels(d.get("speed", 1), float, 1, 20, "speed"),
                   multipliers=_levels(d.get("multiplier", 1), int, 1, 10, "multiplier"),
                   copy_jitter=seconds(d.get("copy_jitter", "1s")), identity=identity,
                   strict_identity=bool(d.get("strict_identity", False)),
                   source_from=source_from, client_tags_from=client_tags_from,
                   drain_timeout=seconds(d.get("drain_timeout", "10m")), store_sql=store, seed=int(d.get("seed", 1)),
                   max_in_flight=int(d.get("max_in_flight", 512)), max_queries=int(d.get("max_queries", 200_000)),
                   include_harness=bool(d.get("include_harness", False)),
                   source_cluster=src.get("cluster"), raw=d)

    def workload(self) -> dict:
        return {"table": self.table, "from": self.start.isoformat(), "to": self.end.isoformat(),
                "filters": self.filters, "min_wall_time": self.min_wall_time, "columns": self.columns,
                "include_harness": self.include_harness}


# ---------------------------------------------------------------- reading the source
def _describe(session, table: str) -> set[str]:
    r = session.execute(f"DESCRIBE {table_name(table)}")
    return {str(row[0]).lower() for row in r.rows or []}


def _filter_condition(spec: ReplaySpec, name: str, value: Any, present: dict[str, str]) -> tuple[str, list] | None:
    """SQL condition (with ? parameters) of one include/exclude filter, None if empty."""
    f = FILTERS[name]
    if f not in present:
        raise ReplayError(f"filter {name} needs the column of `{f}`, which the source table does not have")
    col = _quote(present[f])
    spec_v = value if isinstance(value, dict) else {"include": value}
    parts, params = [], []
    for mode in ("include", "exclude"):
        items = spec_v.get(mode) or []
        items = items if isinstance(items, list) else [items]
        if not items:
            continue
        exact = [str(x) for x in items if not str(x).startswith(("^", "re:"))]
        rx = [str(x).removeprefix("re:") for x in items if str(x).startswith(("^", "re:"))]
        for r in rx:
            re.compile(r)
        if f == "resource_group":
            target = f"array_join(coalesce({col}, ARRAY[]), '.')"
        elif f == "query_type":
            target = f"upper(coalesce({col}, ''))"
        else:
            target = f"coalesce(CAST({col} AS varchar), '')"
        if f == "client_tags":
            conds = ([f"contains(coalesce({col}, ARRAY[]), ?)" for _ in exact]
                     + [f"any_match(coalesce({col}, ARRAY[]), t -> regexp_like(t, ?))" for _ in rx])
        else:
            conds = ([f"{target} IN ({', '.join('?' for _ in exact)})"] if exact else []) + \
                    [f"regexp_like({target}, ?)" for _ in rx]
        cond = " OR ".join(conds)
        parts.append(f"({cond})" if mode == "include" else f"NOT ({cond})")
        params += exact + rx
    return (" AND ".join(parts), params) if parts else None


def build_queries(spec: ReplaySpec, present: dict[str, str]) -> tuple[str, list, str, list, list[str]]:
    """(select SQL, params, counts SQL, params, reasons): the window de-duplicated, with every filter; and one
    count per reason over the de-duplicated window."""
    c = present
    window_params = [spec.start.isoformat(), spec.end.isoformat()]
    created = _quote(c["create_time"])
    base = (f"SELECT t.*, row_number() OVER (PARTITION BY {_quote(c['query_id'])} ORDER BY {created}) AS ldbench_rn "
            f"FROM {table_name(spec.table)} t WHERE {created} >= from_iso8601_timestamp(?) "
            f"AND {created} < from_iso8601_timestamp(?)")
    conds: list[tuple[str, str, list]] = []   # reason, condition, params
    types = spec.filters.get("query_types") or list(READ_TYPES)
    conds.append(("not a read query type", (f"upper(coalesce({_quote(c['query_type'])}, '')) IN "
                  f"({', '.join('?' for _ in types)})"), list(types)))
    if "output_table" in c:
        conds.append(("writes a table", f"{_quote(c['output_table'])} IS NULL", []))
    if not spec.include_harness:
        if "client_tags" in c:
            conds.append(("replayed by ldbench", (f"NOT any_match(coalesce({_quote(c['client_tags'])}, ARRAY[]), "
                          f"t -> t LIKE '{REPLAY_TAG}=%')"), []))
        if "source" in c:
            conds.append(("ldbench harness", f"coalesce({_quote(c['source'])}, '') NOT LIKE 'ldbench%'", []))
    for name, value in spec.filters.items():
        if name == "query_types":
            continue
        fc = _filter_condition(spec, name, value, c)
        if fc:
            conds.append((f"filter {name}", fc[0], fc[1]))
    if spec.min_wall_time is not None:
        if "wall_time" not in c:
            raise ReplayError("min_wall_time needs the wall time column")
        conds.append(("filter min_wall_time", f"coalesce({_quote(c['wall_time'])}, 0) >= ?",
                      [spec.min_wall_time / spec.time_unit]))
    where = " AND ".join(f"coalesce(({cond}), false)" for _, cond, _ in conds)
    cond_params = [p for _, _, ps in conds for p in ps]
    cols = ", ".join(f"{_quote(v)} AS {_quote(k)}" for k, v in c.items())
    select = (f"SELECT {cols} FROM ({base}) WHERE ldbench_rn = 1 AND {where} "
              f"ORDER BY {created}, {_quote(c['query_id'])} LIMIT {spec.max_queries + 1}")
    counts = ("SELECT count(*), " + ", ".join(f"count_if(NOT coalesce(({cond}), false))" for _, cond, _ in conds)
              + f" FROM ({base}) WHERE ldbench_rn = 1")
    # parameters in the order of their ? in the text: the counts' conditions come before the window
    return select, window_params + cond_params, counts, cond_params + window_params, [r for r, _, _ in conds]


def _execute(session, sql: str, params: list) -> tuple[list[str], list[tuple]]:
    cur = session.conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    return [d[0] for d in cur.description or []], rows


@dataclass
class Window:
    rows: list[dict]
    total: int                  # distinct queries in the window
    removed: dict[str, int]     # by filter (a query can be removed by several)
    skipped: dict[str, int]     # read-only check here
    jobs: list[load.Job]
    templates: dict[str, str]
    texts: dict[str, str]
    truncated: bool


def read_window(session, spec: ReplaySpec) -> Window:
    available = _describe(session, spec.table)
    fmt_required = FORMATS["lakedive-events"]["required"]
    missing = [f"{k} ({v})" for k, v in spec.columns.items() if k in fmt_required and v.lower() not in available]
    if missing:
        raise ReplayError(f"{spec.table} has no column for {', '.join(missing)}")
    present = {k: v for k, v in spec.columns.items() if v.lower() in available}
    select, params, counts, cparams, reasons = build_queries(spec, present)
    log.info("reading %s from %s to %s", spec.table, spec.start.isoformat(), spec.end.isoformat())
    _, crow = _execute(session, counts, cparams)
    total = int(crow[0][0]) if crow else 0
    removed = {r: int(n) for r, n in zip(reasons, crow[0][1:])} if crow else {}
    cols, rows = _execute(session, select, params)
    dicts = [dict(zip(cols, r)) for r in rows]
    truncated = len(dicts) > spec.max_queries
    dicts = dicts[:spec.max_queries]
    skipped: dict[str, int] = {}
    jobs, templates, texts = [], {}, {}
    for row in dicts:
        sql = str(row.get("query") or "")
        problem = read_only_problem(sql)
        if problem:
            skipped[problem] = skipped.get(problem, 0) + 1
            continue
        gid = sqlgroups.group_id(sql)
        if spec.store_sql != "none":
            templates.setdefault(gid, sqlgroups.template(sql))
        if spec.store_sql == "text":
            texts[str(row["query_id"])] = sql
        jobs.append(_job(row, sql, gid, spec))
    return Window(dicts, total, removed, skipped, jobs, templates, texts, truncated)


def _num(v: Any) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _metric(v: Any) -> float | None:
    """A connector metric as the event listener writes it: {"@class": ..., "total": n}, or a bare number."""
    if isinstance(v, dict):
        v = v.get("total")
    return _num(v)


def audit_inputs(value: Any, version: str | None = None) -> list[dict]:
    """ioMetadata.inputs of an audit row (a JSON string, or a list of objects or JSON strings) as
    [{table, bytes, rows, cache_bytes, storage_bytes}]; anything else gives []. `version`: of the original cluster, to
    count what came from storage as in the replayed queries."""
    from .engines.trino.queryprofile import scan_storage_bytes

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    out = []
    for i in value if isinstance(value, list) else []:
        if isinstance(i, str):
            try:
                i = json.loads(i)
            except ValueError:
                continue
        if not isinstance(i, dict) or not i.get("table"):
            continue
        m = i.get("connectorMetrics") if isinstance(i.get("connectorMetrics"), dict) else {}
        out.append({k: v for k, v in {
            "table": f"{i.get('catalogName')}.{i.get('schema')}.{i.get('table')}",
            "bytes": _num(i.get("physicalInputBytes")), "rows": _num(i.get("physicalInputRows")),
            "cache_bytes": _metric(m.get("bytesReadFromCache")),
            "storage_bytes": scan_storage_bytes(
                {"physicalInputDataSize": _num(i.get("physicalInputBytes")),
                 "connectorMetrics": {k: {"total": _metric(v)} for k, v in m.items()}}, version)
            if _num(i.get("physicalInputBytes")) is not None else _metric(m.get("bytesReadExternally"))}.items() if v is not None})
    return out


def _ms(v: Any, unit: float) -> float | None:
    return round(float(v) * unit * 1000, 1) if isinstance(v, (int, float)) else None


def _job(row: dict, sql: str, gid: str, spec: ReplaySpec) -> load.Job:
    created = row["create_time"]
    created = parse_time(created) if not isinstance(created, datetime) else (
        created if created.tzinfo else created.replace(tzinfo=UTC))
    tags = tuple(str(t) for t in (row.get("client_tags") or [])) if spec.client_tags_from == "audit" else ()
    rg = row.get("resource_group")
    ident = Identity(user=str(row["user"]) if spec.identity == "impersonate" and row.get("user") else None,
                     source=(row.get("source") or None) if spec.source_from == "audit" else None,
                     client_tags=tags,
                     client_info=row.get("client_info") or None, timezone=row.get("timezone") or None,
                     catalog=row.get("catalog") or "", schema=row.get("schema") or "")   # "": none, as originally
    meta = {"created": created.isoformat(), "orig_state": row.get("state"),
            "orig_wall_ms": _ms(row.get("wall_time"), spec.time_unit),
            "orig_cpu_ms": _ms(row.get("cpu_time"), spec.time_unit),
            "orig_queued_ms": _ms(row.get("queued_time"), spec.time_unit),
            "orig_rows": row.get("output_rows"), "orig_peak_mem": row.get("peak_memory"),
            "orig_resource_group": ".".join(rg) if isinstance(rg, list) else rg,
            "orig_error_name": row.get("error_name"), "sql_sha256": sha256_text(sql)[:16],
            "orig_input_bytes": _num(row.get("input_bytes")), "orig_input_rows": _num(row.get("input_rows")),
            "orig_net_bytes": _num(row.get("net_bytes")), "orig_out_bytes": _num(row.get("out_bytes")),
            "orig_read_ms": _ms(row.get("read_time"), spec.time_unit),
            "orig_analysis_ms": _ms(row.get("analysis_time"), spec.time_unit),
            "orig_planning_ms": _ms(row.get("planning_time"), spec.time_unit),
            "orig_exec_ms": _ms(row.get("execution_time"), spec.time_unit),
            "orig_rwait_ms": _ms(row.get("resource_waiting_time"), spec.time_unit)}
    tables = audit_inputs(row.get("inputs"), str(row.get("server_version") or ""))
    if tables:
        acc: dict = {}
        for t in tables:
            load.add_table(acc, t["table"], t)
        meta["orig_tables"] = load.compact_tables(acc)
        for k, key in (("cache_bytes", "orig_cache_bytes"), ("storage_bytes", "orig_storage_bytes")):
            vals = [t[k] for t in tables if isinstance(t.get(k), (int, float))]
            if vals:
                meta[key] = sum(vals)
    return load.Job(key=str(row["query_id"]), statements=(sql,), group=gid,
                    at=(created - spec.start).total_seconds(), user=ident.user, identity=ident,
                    meta={k: v for k, v in meta.items() if v is not None})


def _utc(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    return None


def concurrency_curve(rows: list[dict], start: datetime, bucket_s: int = 60) -> list[dict]:
    """Original arrivals and peak concurrency per bucket (from create and end times)."""
    pts = []
    for r in rows:
        c = _utc(r.get("create_time"))
        e = _utc(r.get("end_time"))
        if isinstance(c, datetime):
            pts.append(((c - start).total_seconds(), 1))
            if isinstance(e, datetime):
                pts.append(((e - start).total_seconds(), -1))
    pts.sort()
    out: dict[int, dict] = {}
    running = 0
    for t, d in pts:
        running += d
        b = out.setdefault(int(t // bucket_s), {"t": int(t // bucket_s) * bucket_s, "arrivals": 0, "peak": 0})
        if d > 0:
            b["arrivals"] += 1
        b["peak"] = max(b["peak"], running)
    return [out[k] for k in sorted(out)]


def plan_summary(spec: ReplaySpec, w: Window) -> dict:
    """What a replay of the window would run (dry run)."""
    by_env: dict[str, int] = {}
    for r in w.rows:
        k = f"{r.get('environment') or '?'} / {r.get('server_address') or '?'}"
        by_env[k] = by_env.get(k, 0) + 1
    events = [{"group": j.group, "status": "ok" if j.meta.get("orig_state") == "FINISHED" else "error",
               "wall_ms": j.meta.get("orig_wall_ms"), "cpu_ms": j.meta.get("orig_cpu_ms"),
               "peak_mem": j.meta.get("orig_peak_mem")} for j in w.jobs]
    users = {j.identity.user for j in w.jobs if j.identity and j.identity.user}
    out = {"table": spec.table, "from": spec.start.isoformat(), "to": spec.end.isoformat(),
           "window_queries": w.total, "removed_by_filters": {k: v for k, v in w.removed.items() if v},
           "after_filters": len(w.rows), "skipped": w.skipped, "replayable": len(w.jobs), "truncated": w.truncated,
           "users": len(users), "servers": by_env, "concurrency": concurrency_curve(w.rows, spec.start),
           "top_groups": sqlgroups.aggregate(events, templates=w.templates, top=15)}
    if len(by_env) > 1:
        out["warning"] = ("the window has queries of more than one environment / server address; filter with "
                          "trinonames, environments or server_addresses to replay one cluster")
    return out


def plan_markdown(p: dict) -> str:
    from .report import fmt_ms

    lines = [f"## Replay plan: {p['table']}", "", (f"{p['from']} to {p['to']}: {p['window_queries']} queries in the "
             f"window, {p['after_filters']} after filters, **{p['replayable']} to replay** ({p['users']} users)."), ""]
    if p.get("warning"):
        lines += [f"> **Warning:** {p['warning']}", ""]
    if p["removed_by_filters"]:
        lines += ["Removed by the source query (a query can match several): " + ", ".join(
            f"{k} {v}" for k, v in p["removed_by_filters"].items()), ""]
    if p["skipped"]:
        lines += ["Skipped by the read-only check: " + ", ".join(f"{k} {v}" for k, v in p["skipped"].items()), ""]
    if p["truncated"]:
        lines += ["> **Warning:** more queries than max_queries; the rest is left out.", ""]
    lines += ["Servers: " + ", ".join(f"`{k}` {v}" for k, v in p["servers"].items()), ""]
    if p["concurrency"]:
        lines += ["| minute | arrivals | peak concurrency |", "|---:|---:|---:|"]
        lines += [f"| {c['t'] // 60} | {c['arrivals']} | {c['peak']} |" for c in p["concurrency"]]
        lines.append("")
    if p["top_groups"]:
        lines += ["Original cost by SQL group:", "", "| group | count | CPU | CPU share | p95 wall | template |",
                  "|---|---:|---:|---:|---:|---|"]
        for g in p["top_groups"]:
            share = f"{g['cpu_share'] * 100:.0f}%" if "cpu_share" in g else "–"
            tpl = (g.get("template") or "")[:140].replace("|", "\\|")
            lines.append(f"| `{g['group']}` | {g['count']} | {fmt_ms(g.get('cpu_ms'))} | {share} | "
                         f"{fmt_ms(g.get('wall_ms_p95'))} | `{tpl}` |")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- running
def preflight(conf, users: set[str]) -> dict[str, str]:
    """Run SELECT 1 as every user through impersonation; returns {user: error} of the ones that failed."""
    failed: dict[str, str] = {}

    def check(u: str) -> None:
        try:
            s = conf.new_session(u, identity=Identity(user=u, source="ldbench-preflight"), impersonate=True,
                                 query_info=False)
            s.execute("SELECT 1")
        except Exception as e:  # noqa: BLE001
            failed[u] = mask_secrets(str(getattr(e, "message", None) or e))[:200]

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(check, sorted(users)))
    return failed


def level_jobs(jobs: list[load.Job], multiplier: int, seed: int, jitter: float) -> list[load.Job]:
    if multiplier == 1:
        return list(jobs)
    out = []
    for j in jobs:
        out.append(j)
        for c in range(1, multiplier):
            rng = random.Random(f"{seed}/{j.key}/{c}")
            out.append(load.Job(key=f"{j.key}#{c}", statements=j.statements, group=j.group,
                                at=j.at + rng.uniform(0, jitter), user=j.user, identity=j.identity,
                                meta={**j.meta, "copy": c}))
    return out


def compare_level(events: list[dict], level: str, note: str | None) -> dict:
    ev = [e for e in events if e.get("level") == level and "orig_state" in e]
    ratios, slower, newly_failed, still_failing, rows_differ, rg_differ, matched = [], 0, 0, 0, 0, 0, 0
    for e in ev:
        orig_ok = str(e.get("orig_state")).upper() == "FINISHED" and not e.get("orig_error_name")
        if orig_ok and e.get("status") == "ok":
            matched += 1
            ow = e.get("orig_wall_ms")
            if ow and ow > 0 and e.get("wall_ms") is not None:
                r = e["wall_ms"] / ow
                ratios.append(r)
                slower += r >= 2
            if e.get("orig_rows") is not None and e.get("rows") is not None and e["rows"] != e["orig_rows"]:
                rows_differ += 1
            if e.get("orig_resource_group") and e.get("resource_group") and \
                    e["resource_group"] != e["orig_resource_group"]:
                rg_differ += 1
        elif orig_ok:
            newly_failed += 1
        elif e.get("status") != "ok":
            still_failing += 1
    sr = sorted(ratios)
    out = {"events": len(ev), "matched": matched, "slower_2x": slower, "newly_failed": newly_failed,
           "still_failing": still_failing, "rows_differ": rows_differ, "resource_group_differs": rg_differ,
           "wall_ratio": {"p50": stats.percentile(sr, 50), "p95": stats.percentile(sr, 95),
                          "geomean": stats.geomean(sr)} if sr else {}}
    if note:
        out["note"] = note
    return out


def _cluster_note(window_rows: list[dict], record: dict) -> str | None:
    """'different cluster' when the window was recorded on another environment or version than the target."""
    def most(field_: str):
        vals: dict[str, int] = {}
        for r in window_rows:
            if r.get(field_) is not None:
                vals[str(r[field_])] = vals.get(str(r[field_]), 0) + 1
        return max(vals, key=vals.get) if vals else None

    env, ver = most("environment"), most("server_version")
    cl = (record.get("effective_config") or {}).get("cluster") or {}
    tenv, tver = cl.get("environment"), str(record.get("version") or "")
    if (env and tenv and env != tenv) or (ver and tver and not tver.startswith(str(ver))):
        return f"different cluster: recorded on {env or '?'} Trino {ver or '?'}, replayed on {tenv or '?'} Trino {tver}"
    return None


def _config_dict(d: dict) -> dict:
    """The run config of a replay: an external target by default (the cluster section of the replay)."""
    d = dict(d)
    d.setdefault("benchmark", "tpch")   # only for the shared run config model; no benchmark data is used
    d.setdefault("targets", [{"name": d.get("cluster", {}).get("name") or "cluster", "source": "external"}])
    d.setdefault("timeout", "30m")
    return d


def run_replay(cfg_dict: dict, output: Path) -> Path:
    from . import runner
    from .engines import get as get_engine

    d = _config_dict(cfg_dict)
    spec = ReplaySpec.from_dict(d.get("replay") or {})
    if not spec.table:
        raise ReplayError("replay.source.table is required")
    if (spec.source_cluster or {}).get("type", "external") != "external":
        raise ReplayError("replay.source.cluster must be an external cluster")
    cfg = runconfig.from_dict(d)
    times = timeuse.TimeUse()
    started = time.time()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)) + "-" + stable_hash([cfg.raw, started], 6)
    tag = f"{REPLAY_TAG}={run_id}"
    tele = runner._telemetry_setting(cfg.raw.get("telemetry", True)) or {"interval": "5s"}
    bench = benchmarks.load(cfg.benchmark)
    note = None
    window: Window | None = None
    source_running = None
    if spec.source_cluster:
        source_running = get_engine("trino").start(get_engine("trino").resolve("external"), {}, {},
                                                   cluster={"type": "external", **spec.source_cluster})
    configurations, per_config = {}, {}
    prog = progress.get()
    n_configs = len(list(cfg.configurations()))
    config_index = 0
    for rnd in range(cfg.rounds):
        for t, v in cfg.configurations():
            config_id = f"{t.name}/{v.name}"
            config_index = config_index % n_configs + 1
            target = get_engine(t.engine).resolve(t.source)
            res_lim = t.resources if t.resources is not None else cfg.resources
            clock = times.next(config_id, rnd, t.cluster or cfg.cluster, res_lim)
            with runner.open_configuration(config_id, t, v, target, bench, t.cluster or cfg.cluster, res_lim,
                                           cfg.timeout, None, None, telemetry=tele, label=f"replay-{config_id}",
                                           cluster_profile={"annotations": cfg.raw.get("annotations")}) as conf:
                clock.switch("other")
                configurations[config_id] = conf.record
                if window is None:
                    src = source_running or conf.running
                    s = src.session(None, {}, None, query_info=False,
                                    identity=Identity(source="ldbench-replay-reader", timezone="UTC"))
                    try:
                        window = read_window(s, spec)
                    finally:
                        s.close()
                    log.info("replaying %d of %d queries (skipped %s)", len(window.jobs), window.total, window.skipped)
                    per_round = sum(len(window.jobs) * m for m in spec.multipliers) * len(spec.speeds)
                    prog.plan(per_round * n_configs * cfg.rounds, cfg.rounds, n_configs)
                prog.at(round=rnd + 1, configuration=config_id, index=config_index)
                out = per_config.setdefault(config_id, {"levels": [], "events": [], "skipped": dict(window.skipped)})
                jobs = window.jobs
                if spec.identity == "impersonate":
                    failed = preflight(conf, {j.user for j in jobs if j.user})
                    out["identity_failed"] = failed
                    if failed and spec.strict_identity:
                        raise ReplayError(f"impersonation failed for {len(failed)} users: {sorted(failed)[:10]}")
                    if failed:
                        log.warning("impersonation failed for %d users; their queries are skipped", len(failed))
                        n = sum(1 for j in jobs if j.user in failed)
                        out["skipped"]["impersonation failed"] = n
                        jobs = [j for j in jobs if j.user not in failed]
                live_stats = live.LiveStats(sampler=conf.sampler, progress=prog)
                driver = load.Driver(conf, impersonate=spec.identity == "impersonate",
                                     max_in_flight=spec.max_in_flight, extra_tags=(tag,), listener=live_stats)
                note = _cluster_note(window.rows, conf.record)
                # queries left out for this configuration (impersonation) still count as planned work
                prog.advance((len(window.jobs) - len(jobs)) * sum(spec.multipliers) * len(spec.speeds))
                n_levels = len(spec.speeds) * len(spec.multipliers)
                with live.Publisher(live_stats, prog):
                    for i, (speed, mult) in enumerate((s, m) for s in spec.speeds for m in spec.multipliers):
                        name = f"s{speed:g}-m{mult}" + (f"-r{rnd}" if cfg.rounds > 1 else "")
                        lj = level_jobs(jobs, mult, spec.seed, spec.copy_jitter)
                        window_s = (spec.end - spec.start).total_seconds() / speed
                        log.info("  level %s: %d queries over %.0f s", name, len(lj), window_s)
                        live_stats.level(name, len(lj), index=i + 1, levels=n_levels, speed=speed, multiplier=mult,
                                         round=rnd + 1, window_from=spec.start.isoformat(),
                                         window_to=spec.end.isoformat(), expected_s=window_s)
                        with clock.part("other"):
                            called = time.time()
                            level = driver.run_open(lj, name, speed, spec.drain_timeout)
                            clock.switch("measured", level["start"] - called)   # it starts a moment later
                            clock.switch("drain", window_s)
                        level.update({"multiplier": mult, "round": rnd, "window_s": window_s,
                                      "window_from": spec.start.isoformat(), "window_to": spec.end.isoformat()})
                        out["levels"].append(level)
                out["events"] += driver.events
                clock.switch("stop")
            times.done()
            out["telemetry"] = out.get("telemetry", []) + conf.telemetry
            out["telemetry_info"] = conf.telemetry_info
            out["note"] = note
    if source_running is not None:
        source_running.stop()
    for out in per_config.values():
        out["summary"] = [load.summarize_level(out["events"], lv, out.get("telemetry")) for lv in out["levels"]]
        out["compare"] = {lv["name"]: compare_level(out["events"], lv["name"], out.get("note")) for lv in out["levels"]}
        out["groups"] = sqlgroups.aggregate(out["events"], key="group")
    results = {
        "schema_version": runner.RESULTS_SCHEMA_VERSION,
        "run_id": run_id,
        "name": cfg.raw.get("name") or f"replay {spec.table} {spec.start:%Y-%m-%d %H:%M}",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "duration_seconds": round(time.time() - started, 1),
        "harness": runner._harness_info(),
        "machine": runner.describe_machine(cfg, next(iter(configurations.values()), None)),
        "benchmark": {"name": "replay", "title": "Replay", "scale_factor": "-", "layout": "-", "layouts": []},
        "settings": {"warmup": 0, "repetitions": 0, "rounds": cfg.rounds, "timeout": cfg.timeout,
                     "cluster": mask_tree({k: v for k, v in cfg.cluster.items() if k not in ("password",)})},
        "run_config": {**mask_tree({k: v for k, v in cfg.raw.items() if k != "cluster"}), "kind": "replay"},
        "workload_id": load.workload_id("replay", spec.workload()),
        "selection_sha256": sha256_text(",".join(sorted(j.key for j in (window.jobs if window else []))))[:16],
        "replay": {**spec.workload(), "selected": len(window.jobs) if window else 0,
                   "window_queries": window.total if window else 0,
                   "removed_by_filters": window.removed if window else {}, "speeds": spec.speeds,
                   "multipliers": spec.multipliers, "identity": spec.identity,
                   "source_from": spec.source_from, "client_tags_from": spec.client_tags_from,
                   "store_sql": spec.store_sql, "replay_tag": tag},
        "annotations": mask_tree(cfg.raw.get("annotations") or {}),
        "configurations": list(configurations.values()),
        "load_results": per_config,
        "queries": [],
    }
    if window and spec.store_sql != "none":
        results["sql_templates"] = window.templates
    if window and spec.store_sql == "text":
        results["sql_text"] = window.texts
    return runner.write_result(output, results, times)[0]


def plan(cfg_dict: dict) -> dict:
    """Dry run: read and check the window on the source cluster, run nothing."""
    from .engines import get as get_engine

    d = _config_dict(cfg_dict)
    spec = ReplaySpec.from_dict(d.get("replay") or {})
    cluster = spec.source_cluster or d.get("cluster") or {}
    if cluster.get("type", "external") != "external":
        raise ReplayError("replay plan reads from an external cluster (replay.source.cluster or cluster)")
    eng = get_engine("trino")
    running = eng.start(eng.resolve("external"), {}, {}, cluster={**cluster, "type": "external"})
    s = running.session(None, {}, None, query_info=False, identity=Identity(source="ldbench-replay-reader", timezone="UTC"))
    try:
        w = read_window(s, spec)
    finally:
        s.close()
    p = plan_summary(spec, w)
    p["workload_id"] = load.workload_id("replay", spec.workload())
    return p
