"""Cluster telemetry: a background sampler that records the state of a Trino cluster while a run goes on.

Every `interval` (default 5 s) one session of its own (source `ldbench-telemetry`, left out of every statistic
and of replay sources) reads:

* the `jmx` catalog: QueryManager (running, queued, blocked, waiting for resources, drivers, cumulative
  completed / failed counters), ClusterMemoryManager and the general memory pool, per node CPU load, heap, GC
  count and time, spilled bytes, running splits of the task executor, and every resource group (running, queued);
* the file system cache of the catalogs (Alluxio cache stats: reads and bytes served from the cache and from
  storage, per catalog, summed over nodes) and the in-memory blob cache (hits and misses), when they are on;
* `system.runtime.queries` counted by state and resource group (works without the jmx catalog, and for groups
  without `jmxExport`);
* the harness's own CPU use and the number of queries it has in flight, so a saturated load generator is visible.

Missing sources (no jmx catalog on a remote cluster, no permission) are recorded in `info()["missing"]`; the
sampler never fails the run. Each sample is a flat dict with `ts` (epoch seconds) so it can be aligned with the
query events of load and replay runs.
"""

from __future__ import annotations

import math
import re
import resource
import threading
import time
from collections.abc import Callable
from typing import Any

from .stack import mask_secrets
from .util import log

SOURCE = "ldbench-telemetry"
_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}

# jmx tables (lower-case names, as the jmx connector shows them) and what a sample takes from them
QUERY_MANAGER = "trino.execution:name=querymanager"
CLUSTER_MEMORY = "trino.memory:name=clustermemorymanager"
GENERAL_POOL = "trino.memory:name=general,type=memorypool"
OS = "java.lang:type=operatingsystem"
MEMORY = "java.lang:type=memory"
SPILLER = "trino.spiller:name=spillerstats"
TASK_EXECUTORS = ("trino.execution.executor.dedicated:name=threadperdrivertaskexecutor",
                  "trino.execution.executor.timesharing:name=timesharingtaskexecutor",
                  "trino.execution.executor:name=taskexecutor")
MAX_GROUPS = 50
_GROUP_LIMIT_COLUMNS = {"hardconcurrencylimit": "hardConcurrencyLimit", "softconcurrencylimit": "softConcurrencyLimit",
                        "maxqueuedqueries": "maxQueued", "softmemorylimitbytes": "softMemoryLimitBytes",
                        "schedulingpolicy": "schedulingPolicy", "schedulingweight": "schedulingWeight"}
GROUPS_EVERY_S = 30.0   # how often to look for resource groups that Trino created since the last look
# file system cache: Trino >= 477 (blob cache manager) and older versions (fs.cache in the catalog)
FS_CACHE_PREFIXES = ("io.trino.blob.cache.alluxio:", "io.trino.filesystem.alluxio:")
MEMORY_CACHE_PREFIXES = ("io.trino.blob.cache.memory:", "io.trino.filesystem.memory:")
_FS_CACHE_COLUMNS = {"cachereads.alltime.count": "cache_reads_total", "cachereads.alltime.total": "cache_read_bytes_total",
                     "externalreads.alltime.count": "external_reads_total",
                     "externalreads.alltime.total": "external_read_bytes_total"}

_QM_COLUMNS = {"runningqueries": "running", "queuedqueries": "queued", "fullyblockedqueries": "blocked",
               "waitingforresourcesqueries": "waiting_for_resources", "runningdrivers": "running_drivers",
               "queueddrivers": "queued_drivers", "blockeddrivers": "blocked_drivers",
               "submittedqueries.totalcount": "submitted_total", "completedqueries.totalcount": "completed_total",
               "failedqueries.totalcount": "failed_total",
               "insufficientresourcesfailures.totalcount": "insufficient_resources_total"}
_CM_COLUMNS = {"clustermemorybytes": "cluster_memory_bytes", "clusterusermemoryreservation": "cluster_user_memory_bytes",
               "clustertotalmemoryreservation": "cluster_total_memory_bytes",
               "querieskilledduetooutofmemory": "killed_oom_total"}


def seconds(value: Any, default: float = 5.0) -> float:
    """"5s", "500ms", "2m", 5 -> seconds."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    m = re.fullmatch(r"\s*([\d.]+)\s*(ms|s|m|h|d)?\s*", str(value))
    if not m:
        raise ValueError(f"not a duration: {value!r} (e.g. 5s, 500ms, 2m)")
    return float(m.group(1)) * _UNITS[m.group(2) or "s"]


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _literal(s: str) -> str:
    """Text inside a SQL string literal (group names come from templates like ${USER}: client controlled)."""
    return s.replace("'", "''")


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _memory_usage(v: Any) -> tuple[float | None, float | None]:
    """(used, max) of a MemoryUsage composite (the jmx connector shows it as text)."""
    s = str(v or "")
    used, mx = re.search(r"\bused=(-?\d+)", s), re.search(r"\bmax=(-?\d+)", s)
    return (float(used.group(1)) if used else None, float(mx.group(1)) if mx and int(mx.group(1)) > 0 else None)


def group_name(table: str) -> str:
    """Resource group path from its jmx table name, e.g. `global.adhoc.bi`."""
    m = re.search(r"name=([^,]+)", table)
    return m.group(1) if m else table


class _Loop:
    """Takes a sample every `interval` in a background thread and adds the harness's own load to it: its CPU (for an
    engine that runs in this process, the engine's too), threads and queries in flight."""

    first_cpu = True   # sample() takes long enough to measure the CPU during the first one

    def __init__(self, interval: Any, in_flight: Callable[[], int] | None = None):
        self.interval = max(1.0, seconds(interval))
        self.in_flight = in_flight
        self.samples: list[dict] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._overhead: list[float] = []

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="ldbench-telemetry", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.interval + 30)

    def info(self) -> dict:
        return {"interval_s": self.interval, "samples": len(self.samples)}

    def sample(self) -> dict[str, Any]:
        return {"ts": round(time.time(), 3)}

    def _before_sample(self, now: float) -> None:
        pass

    def _loop(self) -> None:
        cpu0, t0 = _cpu_seconds(), time.monotonic()
        next_at = time.monotonic()
        while not self._stop.is_set():
            started = time.monotonic()
            self._before_sample(started)
            sample = self.sample()
            cpu1, t1 = _cpu_seconds(), time.monotonic()
            if self.samples or self.first_cpu:
                sample["client_cpu_cores"] = round((cpu1 - cpu0) / (t1 - t0), 3) if t1 > t0 else None
            cpu0, t0 = cpu1, t1
            sample["client_threads"] = threading.active_count()
            if self.in_flight:
                try:
                    sample["client_in_flight"] = self.in_flight()
                except Exception:  # noqa: BLE001
                    sample["client_in_flight"] = None
            sample["sample_ms"] = round((time.monotonic() - started) * 1000, 1)
            self._overhead.append(sample["sample_ms"])
            self.samples.append(sample)
            next_at += self.interval
            self._stop.wait(max(0.0, next_at - time.monotonic()))


class HarnessSampler(_Loop):
    """For an engine without the capability `telemetry`: only what the harness knows about itself."""

    first_cpu = False

    def info(self) -> dict:
        return {**super().info(), "only": "harness"}


class Sampler(_Loop):
    def __init__(self, running, interval: Any = "5s", in_flight: Callable[[], int] | None = None):
        super().__init__(interval, in_flight)
        self.running = running
        self.errors: list[str] = []
        self.missing: list[str] = []
        self.tables: dict[str, list[str]] = {}
        self._session = None
        self._groups_at = 0.0
        self._limits_seen: set[str] = set()

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        try:
            from .engines.trino import Identity

            self._session = self.running.session(None, {}, None, query_info=False,
                                                 identity=Identity(source=SOURCE, catalog="jmx", schema="current"))
        except Exception as e:  # noqa: BLE001
            self._error(f"session: {e}")
            return
        self._discover()
        self._groups_at = time.monotonic()
        super().start()

    def stop(self) -> None:
        super().stop()
        if self._session:
            try:
                self._session.close()
            except Exception as e:  # noqa: BLE001
                log.debug("telemetry session close: %s", e)

    def info(self) -> dict:
        return {"interval_s": self.interval, "samples": len(self.samples), "missing": self.missing,
                "errors": self.errors[:10], "jmx_tables": sorted({t for ts in self.tables.values() for t in ts}),
                "overhead_ms": round(sum(self._overhead) / len(self._overhead), 1) if self._overhead else None}

    # ------------------------------------------------------------ sampling
    def _error(self, msg: str) -> None:
        msg = mask_secrets(msg)
        if len(self.errors) < 50:
            self.errors.append(msg[:300])
        log.debug("telemetry: %s", msg)

    def _rows(self, sql: str) -> tuple[list[str], list[tuple]]:
        r = self._session.execute(sql)
        return [c.lower() for c in (r.columns or [])], r.rows or []

    def _discover(self) -> None:
        try:
            _, rows = self._rows("SELECT table_name FROM jmx.information_schema.tables WHERE table_schema = 'current'")
        except Exception as e:  # noqa: BLE001
            self.missing.append(f"jmx catalog ({mask_secrets(str(e))[:120]})")
            return
        names = {r[0] for r in rows}
        for key, want in (("query_manager", [QUERY_MANAGER]), ("cluster_memory", [CLUSTER_MEMORY]),
                          ("general_pool", [GENERAL_POOL]), ("os", [OS]), ("memory", [MEMORY]),
                          ("spiller", [SPILLER]), ("task_executor", [t for t in TASK_EXECUTORS if t in names][:1])):
            found = [t for t in want if t in names]
            if found:
                self.tables[key] = found
            else:
                self.missing.append(key)
        self.tables["gc"] = sorted(t for t in names if t.startswith("java.lang:") and "type=garbagecollector" in t)
        self._add_groups(names)
        self.tables["fs_cache"] = sorted(t for t in names if t.startswith(FS_CACHE_PREFIXES)
                                         and "type=alluxiocachestats" in t)[:20]
        self.tables["memory_cache"] = sorted(t for t in names if t.startswith(MEMORY_CACHE_PREFIXES))[:20]

    def _add_groups(self, names) -> None:
        # Trino exports a resource group's bean only once a query has used the group, so after a restart
        # most groups are missing at the start of a run; _loop looks again every GROUPS_EVERY_S.
        found = sorted(t for t in names if t.startswith("trino.execution.resourcegroups:")
                       and "type=internalresourcegroup" in t)
        known = self.tables.setdefault("groups", [])
        known.extend(t for t in found if t not in known and len(known) < MAX_GROUPS)

    def _rediscover_groups(self) -> None:
        try:
            _, rows = self._rows("SELECT table_name FROM jmx.information_schema.tables WHERE table_schema = 'current' "
                                 "AND table_name LIKE 'trino.execution.resourcegroups:%'")
        except Exception as e:  # noqa: BLE001
            self._error(f"resource groups: {e}")
            return
        self._add_groups({r[0] for r in rows})

    def _group_limits(self, beans: list[str]) -> dict[str, dict]:
        """The configured limits of groups seen for the first time. Trino creates a group's bean only once a query
        uses it, so the cluster profile, read before the run, often misses them; read here, they come with the run."""
        out: dict[str, dict] = {}
        for g in beans:
            self._limits_seen.add(g)
            try:
                cols, rows = self._rows(f"SELECT * FROM jmx.current.{_quote(g)}")
            except Exception as e:  # noqa: BLE001
                self._error(f"{g}: {e}")
                continue
            if rows:
                row = dict(zip(cols, rows[0]))
                lim = {k: row[c] for c, k in _GROUP_LIMIT_COLUMNS.items() if row.get(c) is not None}
                if lim:
                    out[group_name(g)] = lim
        return out

    def _before_sample(self, now: float) -> None:
        if now - self._groups_at >= GROUPS_EVERY_S and "jmx catalog" not in " ".join(self.missing):
            self._groups_at = now
            self._rediscover_groups()

    def sample(self) -> dict[str, Any]:
        s: dict[str, Any] = {"ts": round(time.time(), 3)}
        t = self.tables

        def each(key: str, fn) -> None:
            for table in t.get(key, []):
                try:
                    cols, rows = self._rows(f"SELECT * FROM jmx.current.{_quote(table)}")
                    fn(table, cols, rows)
                except Exception as e:  # noqa: BLE001 - one missing bean only loses its metrics
                    self._error(f"{table}: {e}")

        def first(mapping):
            def fn(_table, cols, rows):
                if rows:
                    row = dict(zip(cols, rows[0]))
                    for c, k in mapping.items():
                        if _num(row.get(c)) is not None:
                            s[k] = _num(row[c])
            return fn

        each("query_manager", first(_QM_COLUMNS))
        if s.get("running"):
            s["running"] -= 1   # the sampler's own query, running while it reads QueryManager
        each("cluster_memory", first(_CM_COLUMNS))

        def pool(_t, cols, rows):
            reserved = [_num(dict(zip(cols, r)).get("reservedbytes")) for r in rows]
            mx = [_num(dict(zip(cols, r)).get("maxbytes")) for r in rows]
            s["pool_reserved_bytes"] = sum(x for x in reserved if x is not None)
            s["pool_max_bytes"] = sum(x for x in mx if x is not None)
            fr = [a / b for a, b in zip(reserved, mx) if a is not None and b]
            s["pool_reserved_max_frac"] = round(max(fr), 4) if fr else None
        each("general_pool", pool)

        def os_(_t, cols, rows):
            loads = [_num(dict(zip(cols, r)).get("processcpuload")) for r in rows]
            loads = [x for x in loads if x is not None and x >= 0]
            sys_loads = [x for r in rows if (x := _num(dict(zip(cols, r)).get("cpuload")
                                                     or dict(zip(cols, r)).get("systemcpuload"))) is not None and x >= 0]
            s["nodes"] = len(rows)
            if loads:
                s["cpu_load"] = round(sum(loads) / len(loads), 4)
                s["cpu_load_max"] = round(max(loads), 4)
            if sys_loads:
                s["system_cpu_load"] = round(sum(sys_loads) / len(sys_loads), 4)
        each("os", os_)

        def mem(_t, cols, rows):
            used_max = [_memory_usage(dict(zip(cols, r)).get("heapmemoryusage")) for r in rows]
            used = [u for u, _ in used_max if u is not None]
            mx = [m for _, m in used_max if m is not None]
            if used:
                s["heap_used_bytes"] = sum(used)
            if mx:
                s["heap_max_bytes"] = sum(mx)
            fr = [u / m for u, m in used_max if u is not None and m]
            if fr:
                s["heap_used_max_frac"] = round(max(fr), 4)
        each("memory", mem)

        if t.get("gc"):   # one query for every collector
            try:
                _, rows = self._rows(" UNION ALL ".join(
                    f"SELECT collectioncount, collectiontime FROM jmx.current.{_quote(g)}" for g in t["gc"]))
                s["gc_count_total"] = sum(_num(c) or 0 for c, _ in rows)
                s["gc_ms_total"] = sum(_num(ms) or 0 for _, ms in rows)
            except Exception as e:  # noqa: BLE001
                self._error(f"gc: {e}")

        def spill(_t, cols, rows):
            vals = [_num(dict(zip(cols, r)).get("totalspilledbytes")) for r in rows]
            s["spilled_bytes_total"] = sum(v for v in vals if v is not None)
        each("spiller", spill)

        def executor(_t, cols, rows):
            vals = [_num(dict(zip(cols, r)).get("totalrunningsplits") or dict(zip(cols, r)).get("runningsplits"))
                    for r in rows]
            s["running_splits"] = sum(v for v in vals if v is not None)
        each("task_executor", executor)

        def fs_cache(_t, cols, rows):
            for r in rows:   # one row per node
                row = dict(zip(cols, r))
                for c, k in _FS_CACHE_COLUMNS.items():
                    v = _num(row.get(c))
                    if v is not None and math.isfinite(v):
                        s[k] = s.get(k, 0.0) + v
        each("fs_cache", fs_cache)

        def memory_cache(_t, cols, rows):
            for r in rows:
                row = dict(zip(cols, r))
                for c, k in (("hitcount", "memory_cache_hits_total"), ("misscount", "memory_cache_misses_total")):
                    v = _num(row.get(c))
                    if v is not None:
                        s[k] = s.get(k, 0.0) + v
        each("memory_cache", memory_cache)

        if t.get("groups"):
            groups: dict[str, list] = {}
            try:
                sql = " UNION ALL ".join(
                    f"SELECT '{_literal(group_name(g))}' AS g, runningqueries, queuedqueries FROM jmx.current.{_quote(g)}"
                    for g in t["groups"])
                _, rows = self._rows(sql)
                for g, running, queued in rows:
                    cur = groups.setdefault(g, [0, 0])
                    cur[0] += _num(running) or 0
                    cur[1] += _num(queued) or 0
                s["groups"] = groups
            except Exception as e:  # noqa: BLE001
                self._error(f"resource groups: {e}")
            limits = self._group_limits([g for g in t["groups"] if g not in self._limits_seen])
            if limits:
                s["group_limits"] = limits

        try:   # works without the jmx catalog; also gives resource groups that are not exported to JMX
            _, rows = self._rows("SELECT array_join(coalesce(resource_group_id, ARRAY[]), '.'), state, count(*) "
                                 "FROM system.runtime.queries WHERE state NOT IN ('FINISHED', 'FAILED') AND "
                                 f"coalesce(source, '') <> '{SOURCE}' GROUP BY 1, 2")
            states: dict[str, int] = {}
            by_group: dict[str, list] = {}
            for g, st, n in rows:
                states[str(st)] = states.get(str(st), 0) + int(n)
                if g:
                    cur = by_group.setdefault(str(g), [0, 0])
                    cur[1 if st in ("QUEUED", "WAITING_FOR_RESOURCES") else 0] += int(n)
            s["states"] = states
            if by_group:   # groups Trino has not exported to JMX yet count from the query list
                merged = s.setdefault("groups", {})
                for g, v in by_group.items():
                    merged.setdefault(g, v)
        except Exception as e:  # noqa: BLE001
            self._error(f"system.runtime.queries: {e}")
        return s


def cache_hit_ratio(cached: float | None, external: float | None) -> float | None:
    """Share of the bytes read that came from the file system cache."""
    if cached is None or external is None or cached + external <= 0:
        return None
    return round(cached / (cached + external), 4)


def _cpu_seconds() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF)
    return r.ru_utime + r.ru_stime


# ---------------------------------------------------------------- aggregation for summaries
def window(samples: list[dict], start: float | None = None, end: float | None = None) -> dict[str, Any]:
    """Peaks and totals of the samples between epoch `start` and `end`: what a load level or replay did to the
    cluster."""
    ss = [s for s in samples if (start is None or s["ts"] >= start) and (end is None or s["ts"] <= end)]
    if not ss:
        return {}

    def peak(k):
        vals = [s[k] for s in ss if isinstance(s.get(k), (int, float))]
        return max(vals) if vals else None

    def mean(k):
        vals = [s[k] for s in ss if isinstance(s.get(k), (int, float))]
        return sum(vals) / len(vals) if vals else None

    def delta(k):
        vals = [s[k] for s in ss if isinstance(s.get(k), (int, float))]
        return (vals[-1] - vals[0]) if len(vals) > 1 else None

    out = {"samples": len(ss), "peak_running": peak("running"), "peak_queued": peak("queued"),
           "mean_running": mean("running"), "mean_queued": mean("queued"),
           "peak_cpu_load": peak("cpu_load_max"), "mean_cpu_load": mean("cpu_load"),
           "peak_heap_frac": peak("heap_used_max_frac"), "peak_pool_frac": peak("pool_reserved_max_frac"),
           "peak_cluster_memory_bytes": peak("cluster_total_memory_bytes"),
           "gc_ms": delta("gc_ms_total"), "gc_count": delta("gc_count_total"),
           "spilled_bytes": delta("spilled_bytes_total"), "killed_oom": delta("killed_oom_total"),
           "insufficient_resources": delta("insufficient_resources_total"),
           "peak_client_cpu_cores": peak("client_cpu_cores"), "peak_client_in_flight": peak("client_in_flight"),
           "cache_read_bytes": delta("cache_read_bytes_total"),
           "external_read_bytes": delta("external_read_bytes_total"),
           "cache_reads": delta("cache_reads_total"), "external_reads": delta("external_reads_total"),
           "memory_cache_hits": delta("memory_cache_hits_total"),
           "memory_cache_misses": delta("memory_cache_misses_total")}
    hit = cache_hit_ratio(out.get("cache_read_bytes"), out.get("external_read_bytes"))
    if hit is not None:
        out["cache_hit_ratio"] = hit
    groups: dict[str, dict] = {}
    for s in ss:
        for g, (running, queued) in (s.get("groups") or {}).items():
            cur = groups.setdefault(g, {"peak_running": 0, "peak_queued": 0})
            cur["peak_running"] = max(cur["peak_running"], running)
            cur["peak_queued"] = max(cur["peak_queued"], queued)
    if groups:
        out["groups"] = groups
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items() if v is not None}
