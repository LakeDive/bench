"""Trino engine plugin."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import trino

from ... import command_cluster, cpumeter, images, kube, login, procs
from ...masking import mask_command, mask_manifests, mask_properties, mask_text
from ...stack import NETWORK
from ...util import StopWaiting, home, is_offline, log, mirrored, run, runtime, wait_until
from ..base import ResolvedTarget, StatementResult
from . import config as cfg
from . import plans
from . import target as tgt

HOST_PORT = 18080
OPA_PROCESS_PORT = 18182   # OPA of the process runtime (18181 is the catalog)
CONTAINER = "ldbench-trino"
USER = "ldbench"
OPA_CONTAINER = "ldbench-opa"
OPA_IMAGE = os.environ.get("LDBENCH_OPA_IMAGE") or mirrored("openpolicyagent/opa:1.5.1")
DEFAULT_POLICY = Path(__file__).resolve().parent / "opa" / "default.rego"

_DURATION_UNITS = {"ns": 1e-6, "us": 1e-3, "ms": 1.0, "s": 1e3, "m": 6e4, "h": 3.6e6, "d": 8.64e7}
_SIZE_UNITS = {"B": 1, "kB": 1e3, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "PB": 1e15}

# QueryStats fields kept from /v1/query/{id}. Durations -> *_ms, data sizes -> *_bytes.
_DURATIONS = ["elapsedTime", "queuedTime", "resourceWaitingTime", "analysisTime", "planningTime", "executionTime",
              "totalCpuTime", "totalScheduledTime", "totalBlockedTime", "physicalInputReadTime"]
_SIZES = ["peakUserMemoryReservation", "peakTotalMemoryReservation", "spilledDataSize",
          "physicalInputDataSize", "processedInputDataSize", "rawInputDataSize",
          "internalNetworkInputDataSize", "outputDataSize", "physicalWrittenDataSize"]
_COUNTS = ["physicalInputPositions", "processedInputPositions", "rawInputPositions",
           "outputPositions", "totalDrivers"]


def _duration_ms(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*([\d.]+)\s*([a-z]+)\s*", str(v))
    return float(m.group(1)) * _DURATION_UNITS[m.group(2)] if m and m.group(2) in _DURATION_UNITS else None


def _size_bytes(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*([\d.]+)\s*([A-Za-z]+)\s*", str(v))
    return float(m.group(1)) * _SIZE_UNITS[m.group(2)] if m and m.group(2) in _SIZE_UNITS else None


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def extract_stats(info: dict, version: str | None = None) -> dict[str, Any]:
    """`version`: of the cluster; without it, bytes read from storage are only those that a cache loaded."""
    qs = info.get("queryStats") or {}
    out: dict[str, Any] = {}
    for k in _DURATIONS:
        out[_snake(k).removesuffix("_time") + "_ms" if k.endswith("Time") else _snake(k)] = _duration_ms(qs.get(k))
    for k in _SIZES:
        out[_snake(k).removesuffix("_data_size") + "_bytes"] = _size_bytes(qs.get(k))
    for k in _COUNTS:
        out[_snake(k)] = qs.get(k)
    inputs = []
    for i in info.get("inputs") or []:
        inputs.append({
            "table": f"{i.get('catalogName')}.{i.get('schema')}.{i.get('table')}",
            "columns": len(i.get("columns") or []),
            "physical_input_bytes": _size_bytes(i.get("physicalInputBytes")),
            "physical_input_rows": i.get("physicalInputRows"),
        })
    if inputs:
        out["inputs"] = inputs
    storage = _read_from_storage(info, version)
    out.update(_scan_metrics(qs))
    if storage:
        out["scan_bytes_read_storage"] = sum(storage.values())
    tables = table_scans(info, storage)
    if tables:
        out["tables"] = tables
    return {k: v for k, v in out.items() if v is not None}


_SCAN_TABLE = re.compile(r"^([^:\s]+):([^.\s]+)\.([^$@\s]+)")
MAX_TABLES = 20


def scan_table_name(descriptor_table: str) -> str:
    """`iceberg:tpch.lineitem$data@123` (a scan node's table) -> `iceberg.tpch.lineitem`."""
    m = _SCAN_TABLE.match(descriptor_table or "")
    return ".".join(m.groups()) if m else str(descriptor_table)[:120]


def _scan_nodes(node: dict, out: dict[str, str]) -> None:
    table = (node.get("descriptor") or {}).get("table")
    if table and node.get("id") is not None:
        out[str(node["id"])] = scan_table_name(table)
    for child in node.get("children") or []:
        _scan_nodes(child, out)


def _read_from_storage(info: dict, version: str | None) -> dict[tuple, int]:
    from .queryprofile import read_from_storage

    try:
        return read_from_storage(info, version)
    except (AttributeError, KeyError, TypeError, ValueError) as e:   # never fail a measured query over a statistic
        log.debug("no bytes from storage per scan: %r", e)
        return {}


def table_scans(info: dict, storage: dict[tuple, int] | None = None) -> list[dict]:
    """What each table scan read, summed per table: bytes and rows from storage, the time reading them, and the
    bytes Iceberg read from the file system cache and from storage. Scans are matched to tables through the scan
    nodes of each stage's plan (operator summaries only name the stage and the plan node). `storage`: bytes from storage
    per scan operator, where Trino's own number leaves some out (read_from_storage)."""
    nodes: dict[tuple[str, str], str] = {}
    for stage in ((info.get("stages") or {}).get("stages") or []):
        rep = (stage.get("plan") or {}).get("jsonRepresentation")
        if not rep:
            continue
        try:
            found: dict[str, str] = {}
            _scan_nodes(json.loads(rep), found)
        except (ValueError, TypeError, AttributeError):
            continue
        sid = str(stage.get("stageId", "")).rsplit(".", 1)[-1]
        for node_id, table in found.items():
            nodes[(sid, node_id)] = table
    columns: dict[str, int] = {}
    for i in info.get("inputs") or []:
        name = f"{i.get('catalogName')}.{i.get('schema')}.{i.get('table')}"
        columns[name] = max(columns.get(name, 0), len(i.get("columns") or []))
    only = next(iter(columns)) if len(columns) == 1 else None
    out: dict[str, dict] = {}
    for op in (info.get("queryStats") or {}).get("operatorSummaries") or []:
        table = nodes.get((str(op.get("stageId")), str(op.get("planNodeId"))))
        if table is None:
            if not only or "Scan" not in str(op.get("operatorType", "")):
                continue
            table = only
        t = out.setdefault(table, {"table": table, "bytes": 0.0, "rows": 0, "read_ms": 0.0})
        t["bytes"] += _size_bytes(op.get("physicalInputDataSize")) or 0
        t["rows"] += op.get("physicalInputPositions") or 0
        t["read_ms"] += _duration_ms(op.get("physicalInputReadTime")) or 0
        for name, key in (("bytesReadFromCache", "cache_bytes"), ("bytesReadExternally", "storage_bytes"),
                          ("dataFiles", "data_files")):
            total = ((op.get("connectorMetrics") or {}).get(name) or {})
            total = total.get("total") if isinstance(total, dict) else None
            if key == "storage_bytes":
                total = (storage or {}).get((str(op.get("stageId")), op.get("pipelineId"), op.get("operatorId")), total)
            if isinstance(total, (int, float)):
                t[key] = t.get(key, 0) + total
    for name, t in out.items():
        if name in columns:
            t["columns"] = columns[name]
        t["read_ms"] = round(t["read_ms"], 1)
    return sorted(out.values(), key=lambda t: -t["bytes"])[:MAX_TABLES]


# Connector metrics reported by table scans (Iceberg connector in recent Trino versions),
# summed over all scans of the query. They show what pruning did: how many data files
# and manifests were read or skipped, and how many bytes came from storage or the cache.
_SCAN_METRICS = {
    "dataFiles": "scan_data_files",
    "dataFileSizeBytes": "scan_data_file_bytes",
    "dataManifests": "scan_data_manifests",
    "skippedDataManifests": "scan_skipped_data_manifests",
    "positionalDeleteFiles": "scan_positional_delete_files",
    "equalityDeleteFiles": "scan_equality_delete_files",
    "deletionVectorFiles": "scan_deletion_vector_files",
    "bytesReadExternally": "scan_bytes_read_storage",
    "bytesReadFromCache": "scan_bytes_read_cache",
    "ParquetSelectedPositionsPushdowns": "scan_parquet_selected_positions_pushdowns",
}


def _scan_metrics(qs: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for op in qs.get("operatorSummaries") or []:
        for name, m in (op.get("connectorMetrics") or {}).items():
            key = _SCAN_METRICS.get(name)
            total = m.get("total") if isinstance(m, dict) else None
            if key and isinstance(total, (int, float)):
                out[key] = out.get(key, 0) + total
    df = qs.get("dynamicFiltersStats") or {}
    if df.get("totalDynamicFilters") is not None:
        out["dynamic_filters"] = df.get("totalDynamicFilters")
        out["dynamic_filters_completed"] = df.get("dynamicFiltersCompleted")
    return out


@dataclass
class Access:
    """How the harness reaches a cluster: the login (principal) with its password or token, and TLS verification.
    Sessions can run as another user than the principal (impersonation: Trino asks access control whether the
    principal may act as that user)."""

    user: str = USER
    password: str | None = field(default=None, repr=False)
    verify: bool | str = True
    token: login.TokenAuth | None = None

    def http_auth(self) -> tuple[str, str] | login.TokenAuth | None:
        """The login for `requests`."""
        return self.token or ((self.user, self.password) if self.password else None)


def connect_auth(user: str, password: str | None, token: login.TokenAuth | None) -> dict[str, Any]:
    """The login as arguments of trino.dbapi.connect()."""
    if token:
        return token.connect_args()
    return {"auth": trino.auth.BasicAuthentication(user, password) if password else None}


@dataclass
class Identity:
    """Who a query runs as and what the client says about itself: Trino selects resource groups and session
    property defaults from these, and access control (OPA) decides per user."""

    user: str | None = None
    source: str | None = None
    client_tags: tuple[str, ...] = ()
    client_info: str | None = None
    timezone: str | None = None
    catalog: str | None = None
    schema: str | None = None

    def key(self) -> tuple:
        return (self.user, self.source, self.client_tags, self.client_info, self.timezone, self.catalog, self.schema)


# Trino's error names that are not a failure of the query itself (base.ERROR_KINDS)
_ERROR_KINDS = {
    "EXCEEDED_TIME_LIMIT": "timeout", "EXCEEDED_CPU_LIMIT": "timeout", "EXCEEDED_SCAN_LIMIT": "timeout",
    "USER_CANCELED": "cancelled", "ADMINISTRATIVELY_KILLED": "cancelled",
    "QUERY_QUEUE_FULL": "rejected", "QUERY_REJECTED": "rejected", "EXCEEDED_GLOBAL_MEMORY_LIMIT": "rejected",
    "CLUSTER_OUT_OF_MEMORY": "rejected",
}


def error_kind(error_name: str | None) -> str | None:
    return _ERROR_KINDS.get(error_name)


class TrinoSession:
    def __init__(self, base_url: str, schema: str | None, session_properties: dict[str, Any], user: str = USER,
                 catalog: str | None = "iceberg", password: str | None = None, verify: bool | str = True,
                 principal: str | None = None, source: str | None = None, client_tags=None,
                 client_info: str | None = None, timezone: str | None = None, query_info: bool = True,
                 token: login.TokenAuth | None = None, version: str | None = None):
        """`version`: of the cluster (extract_stats). `principal`: who logs in (with `password`); default `user`; with `token` the token says it.
        `query_info`: fetch /v1/query/{id} after every statement for the engine statistics (one request per
        statement)."""
        u = urlparse(base_url)
        self.base_url = base_url.rstrip("/")
        self.user = user
        self.principal = principal or user
        self.catalog = catalog
        self.http_auth = Access(self.principal, password, verify, token).http_auth()
        self.verify = verify
        self.query_info = query_info
        self.version = version
        self.last_info: dict = {}
        self._cursor = None
        headers = {"X-Trino-Client-Info": client_info} if client_info else None
        self.conn = trino.dbapi.connect(
            host=u.hostname, port=u.port or (443 if u.scheme == "https" else 80), http_scheme=u.scheme,
            user=user, catalog=catalog, schema=schema, verify=verify,
            **connect_auth(self.principal, password, token),
            session_properties={k: str(v) for k, v in session_properties.items()},
            request_timeout=3600, source=source or "ldbench", client_tags=list(client_tags or []) or None,
            timezone=timezone, http_headers=headers,
        )

    def _query_info(self, query_id: str | None) -> dict:
        if not query_id or not self.query_info:
            return {}
        try:
            r = requests.get(f"{self.base_url}/v1/query/{query_id}", headers={"X-Trino-User": self.user},
                             auth=self.http_auth, verify=self.verify, timeout=30)
            return r.json() if r.ok else {}
        except (requests.RequestException, ValueError):
            return {}

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        """`fetch=False` reads the result in batches and only counts the rows."""
        cur = self.conn.cursor()
        self._cursor = cur
        t0 = time.perf_counter()
        try:
            cur.execute(sql)
            if fetch:
                rows = cur.fetchall()
                count = len(rows)
            else:
                rows, count = None, 0
                while batch := cur.fetchmany(1000):
                    count += len(batch)
        except Exception as e:
            if kind := error_kind(getattr(e, "error_name", None)):
                e.error_kind = kind
            raise
        finally:
            self._cursor = None
        wall_ms = (time.perf_counter() - t0) * 1000
        columns = [d[0] for d in cur.description] if cur.description else None
        info = self._query_info(cur.query_id)
        self.last_info = info  # full query info of the last statement (profile pass, resource group)
        return StatementResult(rows, columns, cur.query_id, wall_ms,
                               extract_stats(info, self.version), count)

    def cancel(self) -> None:
        """Cancel the running statement (from another thread)."""
        cur = self._cursor
        if cur is not None:
            try:
                cur.cancel()
            except Exception as e:  # noqa: BLE001 - it may just have finished
                log.debug("cancel: %s", e)

    def explain(self, sql: str) -> str | None:
        cur = self.conn.cursor()
        cur.execute(f"EXPLAIN (TYPE DISTRIBUTED) {sql}")
        rows = cur.fetchall()
        return rows[0][0] if rows else None

    def query_profile(self, sql: str) -> dict:
        """Run the statement and return where its time went, from the query info Trino keeps of every query."""
        from .queryprofile import query_profile

        r = self.execute(sql, fetch=False)
        info = self.last_info
        for _ in range(20):   # the last task reports can arrive after the last row
            if info.get("finalQueryInfo"):
                break
            time.sleep(0.25)
            info = self._query_info(r.query_id)
        if not info.get("finalQueryInfo") or info.get("pruned"):
            raise RuntimeError("the cluster did not return the complete query info")
        node = requests.get(f"{self.base_url}/v1/info", timeout=30, auth=self.http_auth, verify=self.verify).json()
        return query_profile(info, r.wall_ms, (node.get("nodeVersion") or {}).get("version"))

    def close(self) -> None:
        self.conn.close()


def _cluster_info(base_url: str, user: str = USER, access: Access | None = None) -> dict:
    """Version and active nodes as reported by the running cluster."""
    access = access or Access(user)
    # Trino answers /v1/info without a login; a gateway in front of it may want the token
    info = requests.get(f"{base_url}/v1/info", timeout=5, auth=access.token, verify=access.verify).json()
    conn = trino.dbapi.connect(**_conn_args(base_url, access.user), verify=access.verify, source="ldbench",
                               **connect_auth(access.user, access.password, access.token))
    cur = conn.cursor()
    cur.execute("SELECT node_id, coordinator, node_version FROM system.runtime.nodes WHERE state = 'active'")
    nodes = cur.fetchall()
    conn.close()
    return {"starting": info.get("starting", True), "version": (info.get("nodeVersion") or {}).get("version"),
            "environment": info.get("environment"),
            "nodes": len(nodes), "workers": sum(1 for n in nodes if not n[1]),
            "node_versions": sorted({n[2] for n in nodes})}


def _check_restarted(base_url: str, elapsed: float) -> None:
    """Without this, a restart command that does nothing would measure the previous configuration again."""
    uptime = _duration_ms(requests.get(f"{base_url}/v1/info", timeout=5).json().get("uptime"))
    if uptime is None or uptime / 1000 > elapsed:
        raise RuntimeError("the cluster's restart command did not restart Trino: it must return after the old "
                           f"coordinator stopped (uptime {uptime and round(uptime / 1000)} s, restart began "
                           f"{elapsed:.0f} s ago)")


def _conn_args(base_url: str, user: str) -> dict:
    u = urlparse(base_url)
    return {"host": u.hostname, "port": u.port or (443 if u.scheme == "https" else 80),
            "http_scheme": u.scheme, "user": user}


def external_access(cluster: dict) -> Access:
    """Login for a cluster section with `user`, one of `password_env`, `token_env` and `token_file` (login.py: never
    the secret itself) and `insecure` / LDBENCH_CA_BUNDLE for TLS."""
    login.check({**cluster, "type": "external"})
    env_name = cluster.get("password_env")
    password = (os.environ.get(env_name) or None) if env_name else None
    token = None
    if cluster.get("token_env") or cluster.get("token_file"):
        token = login.TokenAuth(cluster.get("url") or os.environ.get(cluster.get("url_env") or "TRINO_HOST", ""),
                                env=cluster.get("token_env"), file=cluster.get("token_file"))
    verify: bool | str = True
    if "verify" in cluster:
        return Access(str(cluster.get("user") or USER), password, cluster["verify"], token)
    if cluster.get("insecure"):
        verify = False
    else:
        for var in ("LDBENCH_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
            if (os.environ.get(var) or "").strip():
                verify = os.environ[var].strip()
                break
    return Access(str(cluster.get("user") or USER), password, verify, token)


class RunningTrino:
    def __init__(self, target: ResolvedTarget, effective_config: dict[str, Any], workdir: Path,
                 base_url: str, containers: list[str], access: Access | None = None,
                 catalog: str = "iceberg"):
        self.target = target
        self.effective_config = effective_config
        self.workdir = workdir
        self.base_url = base_url
        self.containers = containers
        self.access = access or Access()   # login of the harness (external clusters: from the cluster section)
        self.catalog = catalog             # default catalog of sessions
        self.side_containers: list[str] = []   # e.g. the OPA server, removed with the cluster
        self.opa_metrics_url: str | None = None  # OPA's Prometheus endpoint on the host, set with access control
        self.processes: list[str] = []   # process runtime: names of procs.start() processes, stopped with the cluster
        self.on_stop: list[Callable[[], None]] = []   # e.g. a Kubernetes release to uninstall, a teardown script
        self.remote_meters: list[dict[str, Any]] = []   # command cluster: parsed from $LDBENCH_CONFIG_DIR/cpu-meters
        self.kube_cluster: Any = None                   # kubernetes cluster: kube.Kube handle
        self.cpu_meter_reason: str | None = None

    def cpu_targets(self) -> list[dict[str, Any]]:
        """Declare Trino's containers, processes, Kubernetes pods, or command-cluster CPU meters."""
        if self.containers:
            out: list[dict[str, Any]] = [{"name": self.containers[0], "role": "coordinator",
                                          "docker": self.containers[0]}]
            out.extend({"name": c, "role": "worker", "docker": c} for c in self.containers[1:])
            out.extend({"name": c, "role": "sidecar", "docker": c} for c in self.side_containers)
            return out
        if self.processes:
            return [{"name": p, "role": "sidecar" if p == OPA_CONTAINER else "coordinator",
                     "pid": lambda p=p: procs.pid_of(p)} for p in self.processes]
        if self.remote_meters:
            return list(self.remote_meters)
        if self.kube_cluster is not None:
            return self._kube_cpu_targets()
        return []

    def _kube_cpu_targets(self) -> list[dict[str, Any]]:
        k = self.kube_cluster
        out: list[dict[str, Any]] = []
        try:
            raw = k.kubectl(["get", "pods", "-l", f"app.kubernetes.io/instance={k.release}",
                             "-o", "json"], check=True)
            for item in (json.loads(raw).get("items") or []):
                name = (item.get("metadata") or {}).get("name")
                comp = ((item.get("metadata") or {}).get("labels") or {}).get("app.kubernetes.io/component", "engine")
                role = "coordinator" if comp == "coordinator" else "worker" if comp == "worker" else comp
                if not name:
                    continue
                containers = [c.get("name") for c in ((item.get("spec") or {}).get("containers") or []) if c.get("name")]
                if len(containers) <= 1:
                    t: dict[str, Any] = {"name": name, "role": role, "pod": name, "kube": k}
                    if containers:
                        t["container"] = containers[0]
                    out.append(t)
                else:
                    primary = next((c for c in containers if "trino" in c or c == comp), containers[0])
                    for cname in containers:
                        crole = role if cname == primary else "sidecar"
                        out.append({"name": f"{name}/{cname}", "role": crole, "pod": name,
                                    "container": cname, "kube": k})
            if self.opa_metrics_url:
                opa_raw = k.kubectl(["get", "pods", "-l", "app=ldbench-opa", "-o", "json"], check=False)
                if opa_raw:
                    for item in (json.loads(opa_raw).get("items") or []):
                        name = (item.get("metadata") or {}).get("name")
                        if not name:
                            continue
                        containers = [c.get("name") for c in ((item.get("spec") or {}).get("containers") or [])
                                      if c.get("name")]
                        if len(containers) <= 1:
                            t = {"name": name, "role": "sidecar", "pod": name, "kube": k}
                            if containers:
                                t["container"] = containers[0]
                            out.append(t)
                        else:
                            for cname in containers:
                                out.append({"name": f"{name}/{cname}", "role": "sidecar", "pod": name,
                                            "container": cname, "kube": k})
        except Exception as e:  # noqa: BLE001
            self.cpu_meter_reason = f"cannot list Kubernetes pods for CPU meter: {e}"
            return []
        return out

    def opa_request_count(self) -> int | None:
        """Policy queries OPA has answered so far (its v1/data requests), None without OPA or when unreadable.
        The runner reads it before and after a query; the difference is the query's `opa_requests`."""
        if not self.opa_metrics_url:
            return None
        try:
            text = requests.get(self.opa_metrics_url, timeout=10).text
        except requests.RequestException:
            return None
        return opa_requests_in(text)

    def session(self, schema: str | None, session_properties: dict[str, Any], user: str | None = None,
                identity: Identity | None = None, impersonate: bool = False, query_info: bool = True) -> TrinoSession:
        """A session as `user` (default: the harness login). `identity` adds what a replayed query's client sent
        (source, client tags, catalog, schema, time zone). `impersonate`: log in as the harness and run as
        `identity.user` / `user` (needs the impersonation right in access control); otherwise the user logs in
        itself, which only works on clusters without authentication."""
        ident = identity or Identity()
        run_as = ident.user or user or self.access.user
        # an identity's catalog / schema replace the defaults; "" means none (a replayed query that had none)
        catalog = self.catalog if ident.catalog is None else (ident.catalog or None)
        schema = schema if ident.schema is None else (ident.schema or None)
        return TrinoSession(self.base_url, schema, session_properties, run_as,
                            catalog=catalog, password=self.access.password, token=self.access.token,
                            verify=self.access.verify,
                            principal=self.access.user if (impersonate or self.access.password) else run_as,
                            source=ident.source, client_tags=ident.client_tags, client_info=ident.client_info,
                            timezone=ident.timezone, query_info=query_info,
                            version=(self.effective_config.get("cluster") or {}).get("version")
                            or getattr(self.target, "version", None))

    def sampler(self, interval: Any = "5s"):
        from ...telemetry import Sampler

        return Sampler(self, interval=interval)

    def cluster_profile(self, annotations: dict) -> dict[str, Any]:
        from ...clusterprofile import discover

        return discover(self, annotations.get("resource_groups_db"))

    def cpu_profile(self, queries, sessions, dest: Path) -> dict[str, Any]:
        from .profiler import profile_cluster

        return profile_cluster(self.containers, queries, sessions, dest)

    def stop(self) -> None:
        for c in self.containers + self.side_containers:
            (self.workdir / f"{c}.log").write_text(run(["docker", "logs", c], capture=True, check=False).stdout or "")
            run(["docker", "rm", "-f", c], capture=True, check=False)
        for name in self.processes:
            procs.stop(name)
            if procs.log_path(name).exists():
                shutil.copy(procs.log_path(name), self.workdir / f"{name}.log")
        for fn in self.on_stop:
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - stopping goes on with the rest
                log.warning("cluster teardown: %s", e)
        self.on_stop = []


def opa_requests_in(metrics: str) -> int | None:
    """Sum of OPA's `http_request_duration_seconds_count` over the policy data API (all status codes)."""
    total, found = 0, False
    for line in metrics.splitlines():
        if line.startswith("http_request_duration_seconds_count{") and 'handler="v1/data"' in line:
            total += int(float(line.rsplit(" ", 1)[1]))
            found = True
    return total if found else None


def _worker_config(coordinator_cfg: dict[str, str]) -> dict[str, str]:
    props = {k: v for k, v in coordinator_cfg.items() if k not in ("node-scheduler.include-coordinator",)}
    props.update({"coordinator": "false", "http-server.http.port": "8080",
                  "discovery.uri": f"http://{CONTAINER}:8080"})
    return props


class TrinoEngine:
    """Starts a Trino cluster for a target.

    Cluster types (``cluster:`` in the run config, globally or per target):

    * ``docker`` (default): coordinator plus ``workers`` worker containers on this host, each
      limited by ``resources`` (memory/cpus per container). ``workers: 0`` is a single node.
    * ``command``: your own infrastructure. ``deploy`` is a shell command that must bring up
      the given image with the rendered configuration (see the LDBENCH_* environment
      variables) and ``url`` is the coordinator URL; ``teardown`` runs at the end. Use it
      with Helm, Terraform, Ansible, etc. (command_cluster.py; example: deploy/aws-ec2-k3s/).
    * ``kubernetes``: one namespace of a Kubernetes cluster, deployed by ldbench itself (ldbench.kube).
    * ``external``: an already running cluster at ``url``. Nothing is deployed and no
      configuration can be applied; the reported version must match the target.
    """

    name = "trino"
    sql_dialect = "trino"
    capabilities = frozenset({"explain", "concurrent_sessions", "telemetry", "cluster_profile", "cpu_profile",
                              "query_profile", "access_control", "external", "kubernetes", "command",
                              "storage_proxy"})
    monitoring_catalogs = ("jmx",)
    normalize_plan = staticmethod(plans.normalize_plan)
    plan_joins = staticmethod(plans.plan_joins)

    def resolve(self, spec: str) -> ResolvedTarget:
        return tgt.resolve(spec)

    def timeout_settings(self, timeout: str) -> dict[str, Any]:
        return {"query_max_execution_time": timeout}

    def prepare_external(self, cluster: dict[str, Any], bench, scale_factor: str, schemas: dict[str, str]) -> None:
        """Loads the tables that are missing in `cluster.catalog` through the cluster itself (external.py)."""
        from ... import external

        acc = external_access(cluster)
        host = cluster.get("url") or os.environ.get(cluster.get("url_env") or "TRINO_HOST", "")
        if not host:
            raise ValueError("an external cluster needs `url` (or `url_env`)")
        catalog = cluster.get("catalog") or "iceberg"
        disc = external.discover_cluster(host, catalog, acc.user, acc.password, verify=acc.verify, token=acc.token)
        if disc.get("cluster_busy"):
            log.warning("the cluster reports %s running queries; timings may be noisy",
                        disc.get("running_queries_at_start"))
        for layout, schema in schemas.items():
            external.ensure_external_dataset(host, catalog, schema, bench, scale_factor, layout, disc, acc.user,
                                             password=acc.password, token=acc.token, verify=acc.verify,
                                             no_load=bool(cluster.get("no_load")),
                                             staging_uri=cluster.get("staging_uri")
                                             or os.environ.get("LDBENCH_STAGING_URI"),
                                             staging_catalog=cluster.get("staging_catalog")
                                             or os.environ.get("LDBENCH_STAGING_CATALOG"))

    def _render(self, target: ResolvedTarget, overrides: dict, catalogs, workdir: Path, workers: int,
                process: bool = False, read_with_images: bool = False):
        """`read_with_images`: read the image's defaults from the registry (no docker here) without the
        process runtime's own settings (a Kubernetes or command cluster from a runner without docker)."""
        if process or read_with_images:
            img = images.pull(target.image)
            image_cfg = img.read("/etc/trino/config.properties") or ""
            image_jvm = img.read("/etc/trino/jvm.config") or ""
        else:
            pull_flag = ["--pull=never"] if is_offline() else []
            image_cfg = run(["docker", "run", "--rm", *pull_flag, "--entrypoint", "cat", target.image,
                             "/etc/trino/config.properties"], capture=True).stdout
            image_jvm = run(["docker", "run", "--rm", *pull_flag, "--entrypoint", "cat", target.image,
                             "/etc/trino/jvm.config"], capture=True, check=False).stdout or ""
        base_cfg = cfg.parse_properties(image_cfg)
        if workers > 0:
            base_cfg.update({"node-scheduler.include-coordinator": "false",
                             "discovery.uri": f"http://{CONTAINER}:8080"})
        if process:   # no port mapping: the coordinator listens on the host port itself
            base_cfg.update({"http-server.http.port": str(HOST_PORT), "discovery.uri": f"http://127.0.0.1:{HOST_PORT}"})
        config_props = cfg.render_config(target.version_number, base_cfg, overrides.get("config"))
        catalog_props, applied = cfg.render_catalogs(target.version_number, list(catalogs), overrides.get("catalog"))
        (workdir / "catalog").mkdir(parents=True, exist_ok=True)
        for old in (workdir / "catalog").glob("*.properties"):
            old.unlink()
        (workdir / "config.properties").write_text(cfg.format_properties(config_props))
        (workdir / "worker-config.properties").write_text(cfg.format_properties(_worker_config(config_props)))
        for name, props in catalog_props.items():
            (workdir / "catalog" / f"{name}.properties").write_text(cfg.format_properties(props))
        jvm = cfg.render_jvm(image_jvm, overrides.get("jvm"))
        (workdir / "jvm.config").unlink(missing_ok=True)
        if jvm:
            (workdir / "jvm.config").write_text(jvm)
            image_jvm = jvm
        return config_props, catalog_props, applied, image_jvm

    def _start_opa_process(self, access: dict, workdir: Path) -> tuple[str, str | None]:
        """OPA of the process runtime: the binary of OPA_IMAGE on a loopback port."""
        policy_dir = workdir / "opa"
        shutil.rmtree(policy_dir, ignore_errors=True)
        policy_dir.mkdir(parents=True)
        shutil.copy(access.get("policy") or DEFAULT_POLICY, policy_dir / "policy.rego")
        opa = images.pull(OPA_IMAGE)
        url = f"http://127.0.0.1:{OPA_PROCESS_PORT}"
        procs.start(OPA_CONTAINER, [str(opa.path("/opa")), "run", "--server", f"--addr=127.0.0.1:{OPA_PROCESS_PORT}",
                                    "--log-level=error", str(policy_dir / "policy.rego")], cwd=policy_dir)

        def opa_ready() -> bool:
            if not procs.running(OPA_CONTAINER):
                raise StopWaiting("OPA exited:\n" + procs.tail(OPA_CONTAINER))
            return requests.get(f"{url}/health", timeout=2).ok

        wait_until(opa_ready, 60, interval=1, what="OPA server")
        log.info("access control %s: OPA %s with %s", access["name"], OPA_IMAGE,
                 Path(access.get("policy") or DEFAULT_POLICY).name)
        return url, f"{url}/metrics"

    def _start_process(self, target: ResolvedTarget, workdir: Path, resources: dict[str, Any],
                       access: bool) -> list[str]:
        """Trino of the process runtime: the image's launcher and JDK, run on this host with the rendered
        configuration. resources.memory plays the container limit: the JVM sizes its heap from MaxRAM as it would
        from a cgroup limit; resources.cpus sets the processors the JVM sees (not enforced)."""
        img = images.pull(target.image)
        trino_home = "/usr/lib/trino"
        etc = workdir / "etc"
        shutil.rmtree(etc, ignore_errors=True)
        etc.mkdir()
        # the image's other files (e.g. cache-manager-memory.properties, named relative to etc/ in its config)
        for f in img.path("/etc/trino").iterdir():
            if f.is_file() and f.name not in ("config.properties", "jvm.config", "node.properties"):
                shutil.copy(f, etc / f.name)
        shutil.copy(workdir / "config.properties", etc / "config.properties")
        (etc / "catalog").symlink_to(workdir / "catalog")
        node = cfg.parse_properties(img.read("/etc/trino/node.properties") or "")
        node.update({"node.id": CONTAINER, "node.data-dir": str(workdir / "data")})
        (etc / "node.properties").write_text(cfg.format_properties(node))
        jvm = (workdir / "jvm.config").read_text() if (workdir / "jvm.config").exists() else \
            (img.read("/etc/trino/jvm.config") or "")
        extra = []
        if resources.get("memory"):
            extra.append(f"-XX:MaxRAM={str(resources['memory']).lower().removesuffix('b')}")
        if resources.get("cpus"):
            extra.append(f"-XX:ActiveProcessorCount={max(1, round(float(resources['cpus'])))}")
        # paths inside the image point into the unpacked image
        (etc / "jvm.config").write_text(jvm.replace(f"{trino_home}/", f"{img.path(trino_home)}/").rstrip("\n")
                                        + "\n" + "".join(f"{x}\n" for x in extra))
        if access:
            shutil.copy(workdir / "access-control.properties", etc / "access-control.properties")
        if (workdir / "resource-groups.json").exists():
            shutil.copy(workdir / "resource-groups.json", etc / "resource-groups.json")
            (etc / "resource-groups.properties").write_text(cfg.format_properties(
                {"resource-groups.configuration-manager": "file",
                 "resource-groups.config-file": str(etc / "resource-groups.json")}))
        java_home = img.path(img.env.get("JAVA_HOME", ""))
        env = {**img.env, "JAVA_HOME": str(java_home),
               "PATH": f"{java_home}/bin:/usr/local/bin:/usr/bin:/bin", "CATALOG_MANAGEMENT": "static"}
        (workdir / "data").mkdir(exist_ok=True)
        procs.start(CONTAINER, [str(img.path(f"{trino_home}/bin/launcher")), "run", f"--etc-dir={etc}",
                                f"--data-dir={workdir / 'data'}"], env=env, cwd=workdir)
        return extra

    def _start_opa(self, access: dict, workdir: Path) -> tuple[str, str | None]:
        """Start the OPA server with the policy; returns its URL inside the docker network and the URL of its
        metrics endpoint on the host (published on a free loopback port; None if the port cannot be found)."""
        policy_dir = workdir / "opa"
        shutil.rmtree(policy_dir, ignore_errors=True)
        policy_dir.mkdir(parents=True)
        shutil.copy(access.get("policy") or DEFAULT_POLICY, policy_dir / "policy.rego")
        run(["docker", "rm", "-f", OPA_CONTAINER], capture=True, check=False)
        tgt.ensure_image(OPA_IMAGE)
        pull_flag = ["--pull=never"] if is_offline() else []
        run(["docker", "run", "-d", *pull_flag, "--name", OPA_CONTAINER, "--hostname", OPA_CONTAINER,
             "--network", NETWORK, "-p", "127.0.0.1::8181", "-v", f"{policy_dir}:/policy:ro", OPA_IMAGE,
             "run", "--server", "--addr=0.0.0.0:8181", "--log-level=error", "/policy/policy.rego"], capture=True)

        def opa_ready() -> bool:
            r = run(["docker", "exec", OPA_CONTAINER, "/opa", "eval", "-f", "raw", "1"], capture=True, check=False)
            if run(["docker", "inspect", "-f", "{{.State.Running}}", OPA_CONTAINER], capture=True,
                   check=False).stdout.strip() == "false":
                raise RuntimeError("OPA exited:\n" + (run(["docker", "logs", OPA_CONTAINER], capture=True,
                                                            check=False).stdout or ""))
            return r.returncode == 0

        wait_until(opa_ready, 60, interval=1, what="OPA server")
        log.info("access control %s: OPA %s with %s", access["name"], OPA_IMAGE,
                 Path(access.get("policy") or DEFAULT_POLICY).name)
        port = run(["docker", "port", OPA_CONTAINER, "8181/tcp"], capture=True, check=False).stdout or ""
        m = re.search(r"127\.0\.0\.1:(\d+)", port)
        return f"http://{OPA_CONTAINER}:8181", (f"http://127.0.0.1:{m.group(1)}/metrics" if m else None)

    def start(self, target: ResolvedTarget, overrides: dict[str, Any], resources: dict[str, Any], *,
              cluster: dict[str, Any] | None = None, catalogs: tuple[str, ...] = ("iceberg",), label: str = "run",
              access_control: dict[str, Any] | None = None) -> RunningTrino:
        """`access_control`: an access control profile (profiles/access/) plus `policy` (path of the OPA policy)."""
        cfg.check_supported(target.version_number)
        cluster = dict(cluster or {"type": "docker"})
        ctype = cluster.get("type", "docker")
        if ctype == "docker" and runtime() == "process":
            ctype = "process"   # same cluster, run without containers (e.g. on Google Colab)
        if ctype == "process" and runtime() != "process":
            raise ValueError("cluster type process needs the process runtime (LDBENCH_RUNTIME=process): the "
                             "stack must listen on the host too")
        workers = int(cluster.get("workers") or 0)
        if ctype == "process" and workers:
            raise ValueError("the process runtime runs a single node (workers: 0)")
        workdir = home() / "engines" / re.sub(r"[^A-Za-z0-9._-]", "_", label)
        workdir.mkdir(parents=True, exist_ok=True)

        if ctype == "external":
            if any(overrides.get(k) for k in ("config", "catalog", "jvm", "resource_groups")):
                raise ValueError("an external cluster cannot apply config/catalog/jvm/resource_groups overrides; use "
                                 "session properties")
            if access_control:
                raise ValueError("access control of an external cluster is configured on the cluster itself")
            url = cluster.get("url") or os.environ.get(cluster.get("url_env") or "TRINO_HOST", "")
            if not url:
                raise ValueError("an external cluster needs `url` (or `url_env`)")
            base_url = url.rstrip("/")
            access = external_access(cluster)
            info = _cluster_info(base_url, access=access)
            if target.version not in ("unknown", "external", info["version"]):
                raise RuntimeError(f"external cluster runs Trino {info['version']}, target is {target.version}")
            shown = {k: v for k, v in cluster.items() if k not in ("password", "verify")}
            running = RunningTrino(target, {"cluster": {**shown, **info}, "resources": "managed externally"},
                                   workdir, base_url, [], access=access,
                                   catalog=str(cluster.get("catalog") or "iceberg"))
            running.cpu_meter_reason = "external cluster has no cgroup v2 access"
            return running

        config_props, catalog_props, applied, image_jvm = self._render(
            target, overrides, catalogs, workdir, workers, process=ctype == "process",
            read_with_images=ctype in ("kubernetes", "command") and runtime() == "process")
        if ctype == "command" and not (workdir / "jvm.config").exists():
            (workdir / "jvm.config").write_text(image_jvm)   # the deployer gets the effective JVM options too
        access_props: dict[str, str] = {}
        on_stop: list[Callable[[], None]] = []   # cleanups of what was started so far (Kubernetes, command)
        (workdir / "access-control.properties").unlink(missing_ok=True)
        groups = overrides.get("resource_groups")
        for f in ("resource-groups.json", "resource-groups.properties"):
            (workdir / f).unlink(missing_ok=True)
        if groups:
            if ctype not in ("docker", "process", "kubernetes"):
                raise ValueError("resource_groups overrides need a docker, process or kubernetes cluster")
            (workdir / "resource-groups.json").write_text(json.dumps(groups, indent=2))
            (workdir / "resource-groups.properties").write_text(cfg.format_properties(
                {"resource-groups.configuration-manager": "file",
                 "resource-groups.config-file": "/etc/trino/resource-groups.json"}))
        if access_control:
            if ctype not in ("docker", "process", "kubernetes"):
                raise ValueError(f"access control {access_control['name']} needs a docker, process or kubernetes "
                                 "cluster (the OPA server runs next to Trino)")
            if ctype == "kubernetes":
                kube_ = kube.get(cluster)
                on_stop.append(lambda: kube_.remove_opa(workdir))   # also when deploying it fails half-way
                opa_url, opa_metrics_url = kube_.deploy_opa(
                    OPA_IMAGE, Path(access_control.get("policy") or DEFAULT_POLICY).read_text())
                log.info("access control %s: OPA %s in namespace %s", access_control["name"], OPA_IMAGE,
                         kube_.namespace)
            elif ctype == "process":
                opa_url, opa_metrics_url = self._start_opa_process(access_control, workdir)
            else:
                if run(["docker", "network", "inspect", NETWORK], capture=True, check=False).returncode != 0:
                    run(["docker", "network", "create", NETWORK], capture=True)
                opa_url, opa_metrics_url = self._start_opa(access_control, workdir)
            access_props = {k: str(v).format(opa_url=opa_url)
                            for k, v in access_control["trino"]["access-control.properties"].items()}
            (workdir / "access-control.properties").write_text(cfg.format_properties(access_props))
        containers: list[str] = []
        processes: list[str] = []
        jvm_extra: list[str] = []
        deployment: dict | None = None
        deployed: command_cluster.Deployment | None = None
        k: kube.Kube | None = None
        if ctype == "process":
            base_url = f"http://127.0.0.1:{HOST_PORT}"
            jvm_extra = self._start_process(target, workdir, resources, bool(access_props))
            processes.append(CONTAINER)
            log.info("starting Trino %s (%s) as a process", target.version, target.image)
        elif ctype == "docker":
            base_url = f"http://127.0.0.1:{HOST_PORT}"
            if run(["docker", "network", "inspect", NETWORK], capture=True, check=False).returncode != 0:
                run(["docker", "network", "create", NETWORK], capture=True)
            names = [CONTAINER] + [f"{CONTAINER}-worker-{i}" for i in range(1, workers + 1)]
            for n in names:
                run(["docker", "rm", "-f", n], capture=True, check=False)
            limits = []
            if resources.get("memory"):
                limits += ["--memory", str(resources["memory"])]
            if resources.get("cpus"):
                limits += ["--cpus", str(resources["cpus"])]
            for i, n in enumerate(names):
                conf = "config.properties" if i == 0 else "worker-config.properties"
                pull_flag = ["--pull=never"] if is_offline() else []
                cmd = ["docker", "run", "-d", *pull_flag, "--name", n, "--hostname", n, "--network", NETWORK, *limits,
                       "-v", f"{workdir / 'catalog'}:/etc/trino/catalog:ro",
                       "-v", f"{workdir / conf}:/etc/trino/config.properties:ro"]
                if (workdir / "jvm.config").exists():
                    cmd += ["-v", f"{workdir / 'jvm.config'}:/etc/trino/jvm.config:ro"]
                if i == 0:
                    cmd += ["-p", f"127.0.0.1:{HOST_PORT}:8080"]
                    if access_props:
                        cmd += ["-v", f"{workdir / 'access-control.properties'}:/etc/trino/access-control.properties:ro"]
                    if groups:
                        cmd += ["-v", f"{workdir / 'resource-groups.json'}:/etc/trino/resource-groups.json:ro",
                                "-v", (f"{workdir / 'resource-groups.properties'}:"
                                      "/etc/trino/resource-groups.properties:ro")]
                run(cmd + [target.image], capture=True)
                containers.append(n)
            log.info("starting Trino %s (%s): coordinator + %d worker(s)", target.version, target.image, workers)
        elif ctype == "command":
            base_url = ""   # known after the deploy
            env = {"LDBENCH_ENGINE": self.name, "LDBENCH_IMAGE": target.image, "LDBENCH_LABEL": label,
                   "LDBENCH_VERSION": target.version, "LDBENCH_CONFIG_DIR": str(workdir),
                   **command_cluster.sizes(cluster, resources)}
            for f in ("deployment.yaml", "coordinator-url", "cpu-meters"):   # written by the deploy script
                (workdir / f).unlink(missing_ok=True)
            meter_token = cpumeter.render_meter_bundle(workdir)
            try:
                deployed = command_cluster.start(cluster, env, label)
            finally:
                cpumeter.cleanup_meter_secret(workdir)
            on_stop.append(deployed.release)
        elif ctype == "kubernetes":
            k = kube.get(cluster)
            on_stop.insert(0, lambda: k.teardown_trino(workdir))
            try:
                etc = kube.image_etc(target.image)
                jvm_text = (workdir / "jvm.config").read_text() if (workdir / "jvm.config").exists() else image_jvm
                coordinator = {"config.properties": (workdir / "config.properties").read_text(), "jvm.config": jvm_text}
                if access_props:
                    coordinator["access-control.properties"] = (workdir / "access-control.properties").read_text()
                if groups:
                    coordinator["resource-groups.json"] = (workdir / "resource-groups.json").read_text()
                    coordinator["resource-groups.properties"] = (workdir / "resource-groups.properties").read_text()
                worker = {"config.properties": (workdir / "worker-config.properties").read_text(), "jvm.config": jvm_text}
                catalog_files = {p.name: p.read_text() for p in sorted((workdir / "catalog").glob("*"))}
                values = kube.trino_values(
                    image=target.image, workers=workers, resources=resources, coordinator_etc=coordinator,
                    worker_etc=worker, etc=etc, catalogs=catalog_files, label=label, pull_secrets=k.pull_secrets,
                    security=k.security, extra=cluster.get("helm_values"))
                deployment = kube.recorded_values(values, {
                    f"{kube.FULLNAME}-coordinator-etc": coordinator, f"{kube.FULLNAME}-worker-etc": worker,
                    f"{kube.FULLNAME}-catalog": catalog_files})
                (workdir / "deployment.json").write_text(json.dumps(deployment, indent=2))
                base_url = k.deploy_trino(values)
            except BaseException:   # a cancelled job too: nothing it started stays in the namespace
                for fn in on_stop:
                    try:
                        fn()
                    except Exception as e:  # noqa: BLE001 - the original error is the one to report
                        log.warning("cleanup after a failed deploy: %s", e)
                raise
            log.info("starting Trino %s (%s) in namespace %s: coordinator + %d worker(s)", target.version,
                     target.image, k.namespace, workers)
        else:
            raise ValueError(f"unknown cluster type {ctype!r}")

        def ready() -> bool:
            if processes and not procs.running(CONTAINER):
                raise StopWaiting(f"Trino exited:\n{procs.tail(CONTAINER, 80)}")
            for c in containers:
                if run(["docker", "inspect", "-f", "{{.State.Running}}", c], capture=True,
                       check=False).stdout.strip() == "false":
                    raise StopWaiting(f"{c} exited:\n" + (run(["docker", "logs", "--tail", "80", c],
                                                                capture=True, check=False).stdout or ""))
            if k and k.ending:
                raise StopWaiting("the run is ending")
            info = _cluster_info(base_url)
            return not info["starting"] and info["nodes"] >= workers + 1

        try:
            if deployed:
                base_url = deployed.url()
            wait_until(ready, float(cluster.get("startup_timeout", 300)),
                       interval=0.25 if containers or processes else 2,   # often only on this machine
                       what=f"Trino {target.version} with {workers} worker(s)")
            if deployed and deployed.restarted_at:
                _check_restarted(base_url, time.monotonic() - deployed.restarted_at)
            info = _cluster_info(base_url)
        except BaseException:   # a cancelled job (SIGTERM -> SystemExit) stops the cluster too
            for c in containers:
                log.error("%s last log lines:\n%s", c, run(["docker", "logs", "--tail", "40", c], capture=True,
                                                             check=False).stdout)
            if processes:
                log.error("Trino last log lines:\n%s", procs.tail(CONTAINER, 40))
            if deployed:   # not kept for the next configuration
                deployed.close()
            failed = RunningTrino(target, {}, workdir, base_url, containers)
            failed.on_stop = on_stop
            failed.side_containers = [OPA_CONTAINER] if access_props and ctype == "docker" else []
            failed.processes = processes + ([OPA_CONTAINER] if access_props and ctype == "process" else [])
            failed.stop()
            raise
        effective = {
            "config.properties": mask_properties(config_props),   # the image's own settings are part of these
            "jvm.config": [mask_text(ln) for ln in image_jvm.splitlines() if ln.strip()] + jvm_extra,
            "catalogs": {n: mask_properties(p) for n, p in catalog_props.items()},
            "profiles_applied": applied,
            "resources": resources,
            "cluster": {"type": ctype, "workers": info["workers"], "nodes": info["nodes"],
                        "node_versions": info["node_versions"],
                        **({"url": mask_text(base_url)} if cluster.get("url") and ctype in ("command", "external")
                           else {})},
        }
        if groups:
            effective["resource-groups.json"] = groups
        if access_props:
            effective["access-control.properties"] = mask_properties(access_props)
            effective["access_control"] = {"name": access_control["name"], "opa_image": OPA_IMAGE,
                                           "policy": Path(access_control.get("policy") or DEFAULT_POLICY).name}
        if ctype == "command":
            effective["cluster"]["deploy"] = mask_command(cluster["deploy"])
            effective["cluster"]["restarted"] = bool(deployed.restarted_at)   # shares a deployment, see `deployments`
            applied_yaml = workdir / "deployment.yaml"
            if applied_yaml.exists():
                # what the deploy script actually applied (e.g. Helm values: heap, resources)
                effective["deployment"] = mask_manifests(applied_yaml.read_text())
        if ctype == "kubernetes":
            k = kube.get(cluster)
            effective["cluster"].update({"namespace": k.namespace, "release": k.release, "access": k.access,
                                         "chart": k._chart_args()[0].rsplit("/", 1)[-1],
                                         "placement": k.placement()})   # pod -> node
            effective["deployment"] = deployment   # the Helm values, secrets masked
        running = RunningTrino(target, effective, workdir, base_url, containers)
        running.on_stop = on_stop
        running.processes = processes + ([OPA_CONTAINER] if access_props and ctype == "process" else [])
        if access_props and ctype == "docker":
            running.side_containers = [OPA_CONTAINER]
        if access_props:
            running.opa_metrics_url = opa_metrics_url
        if ctype == "command":
            meters_path = workdir / "cpu-meters"
            running.remote_meters = cpumeter.parse_meter_file(meters_path, meter_token)
            if not running.remote_meters:
                running.cpu_meter_reason = "command cluster did not write $LDBENCH_CONFIG_DIR/cpu-meters"
        if ctype == "kubernetes" and k is not None:
            running.kube_cluster = k
        return running


ENGINE = TrinoEngine()
