"""Concurrent load: one executor for synthetic benchmark load and for replay.

`Driver` runs jobs on one configuration (runner.Configuration) and records one event per execution:

* closed loop (`run_closed`, load mode): N virtual users, each runs its own seeded sequence of benchmark queries
  and starts the next one when the previous one ends (plus `think_time`), for a fixed duration per level;
* open loop (`run_open`, replay): every job starts at its time, whatever is still running, so queuing and
  resource-group limits show as they did in production. Start lag (actual start - scheduled start) is recorded:
  a growing lag means the harness, not the cluster, was the limit (`max_in_flight`).

Sessions are never shared between threads: each virtual user, and each replay identity per worker thread, gets
its own. Rows are only counted.

Load mode (`run_load`) needs an engine with the capability `concurrent_sessions`: per configuration a fresh engine (as
for benchmark runs), a warmup pass of every selected query, then the user levels in increasing order. Every
configuration gets the same seeded query sequences, so runs and configurations are comparable (`job_lists`). Telemetry
and the cluster profile are recorded for engines that have them.

`wall_ms` of an event runs from the call until the last row is read, with every wait in the harness or in the engine,
and without the time to fetch statistics afterwards. For an engine in this process the driver measures it itself.
"""

from __future__ import annotations

import itertools
import random
import re
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from . import benchmarks, live, progress, runconfig, sqlgroups, stats, tags, telemetry, timeuse
from .engines import need
from .engines.base import ERROR_KINDS
from .masking import mask_text, mask_tree
from .stack import mask_secrets
from .util import log, sha256_text, stable_hash

READ_ONLY_STATEMENT = re.compile(r"^\s*(with|select|\(|values|table|show|describe|explain)\b", re.IGNORECASE)
MAX_EVENTS = 500_000
WARMUP = "warmup"           # level name of events that are not kept
CANCEL_FOR_S = 60           # how long a level waits for the queries that it cancelled
CANCEL_AGAIN_S = 5
DEFAULT_MAX_FAILURE_SHARE = 0.05
DEFAULT_STOP_EARLY_SHARE = 0.9
DEFAULT_STOP_EARLY_MIN_EXECUTIONS = 20


@dataclass
class Job:
    key: str                         # benchmark query id, or the replayed query id
    statements: tuple[str, ...]
    group: str                       # SQL group (sqlgroups.group_id) or the benchmark query id
    at: float = 0.0                  # open loop: seconds after the level start (before speed is applied)
    user: str | None = None
    identity: Any = None             # engines.trino.Identity of a replayed query
    meta: dict = field(default_factory=dict)   # copied into the event (original statistics of a replayed query)


def _short_error(e: Exception) -> tuple[str, str | None, str | None]:
    name = getattr(e, "error_name", None)
    etype = getattr(e, "error_type", None)
    msg = getattr(e, "message", None) or str(e)
    return mask_secrets(str(msg))[:300], name, etype


@dataclass(eq=False)
class _Execution:
    """One that runs. `late`: it outlived its cancel, so its level has recorded it and what comes of it is ignored."""

    ev: dict
    late: bool = False


class _Stopped(Exception):
    """The level ended before the statement was sent."""


class Driver:
    def __init__(self, conf, impersonate: bool = False, max_in_flight: int = 256, extra_tags: tuple[str, ...] = (),
                 listener=None):
        """`listener`: told when a query starts (`started()`) and when its event is recorded (`finished(ev)`),
        e.g. `live.LiveStats` for the live view of a running replay."""
        self.conf = conf
        self.listener = listener
        self.impersonate = impersonate
        self.max_in_flight = max_in_flight
        self.extra_tags = extra_tags
        self.events: list[dict] = []
        self._lock = threading.Lock()
        self._local = threading.local()
        self._active: set = set()          # sessions with a job
        self._running: set[_Execution] = set()
        self._cancelled: set = set()       # sessions that cancel_all() cancelled in this level
        self._sessions: list = []          # every session of the current level, closed when the level ends
        self._stop = threading.Event()     # set after the drain timeout: jobs that have not started are skipped
        self._early_stop = threading.Event()   # set by stop_early: users stop starting new jobs, in-flight finish
        self._in_flight = 0
        self._started = 0                  # executions so far, to see whether one ran alone
        self._in_process = (conf.running.effective_config or {}).get("client") == "in-process"
        self._stop_early_cfg: tuple[bool, float, int] = (False, DEFAULT_STOP_EARLY_SHARE,
                                                         DEFAULT_STOP_EARLY_MIN_EXECUTIONS)
        self._level_total = 0
        self._level_not_ok = 0
        self._level_refused = 0
        self._stopped_early: str | None = None
        if conf.sampler is not None:
            conf.sampler.in_flight = self.in_flight

    def in_flight(self) -> int:
        return self._in_flight

    # ------------------------------------------------------------ sessions and one execution
    def _session(self, job: Job):
        cache = getattr(self._local, "sessions", None)
        if cache is None:
            cache = self._local.sessions = {}
        ident = job.identity
        if ident is not None and self.extra_tags:
            from dataclasses import replace

            ident = replace(ident, client_tags=tuple(dict.fromkeys((*ident.client_tags, *self.extra_tags))))
        key = (job.user, ident.key() if ident is not None else None)
        if key not in cache:
            trino = {"identity": ident, "impersonate": self.impersonate} if ident is not None else {}
            cache[key] = self.conf.open_session(job.user, **trino)
            with self._lock:
                self._sessions.append(cache[key])
        return cache[key]

    def _end_level(self) -> None:
        """Close the level's sessions and forget the caches of every thread, also of this one, which warms up. A
        session with a query that outlived its cancel is closed when that query ends (`execute`)."""
        with self._lock:
            sessions, self._sessions = [s for s in self._sessions if s not in self._active], []
            self._cancelled.clear()
            self._local = threading.local()
        for s in sessions:
            try:
                s.close()
            except Exception as e:  # noqa: BLE001
                log.debug("session close: %s", e)
        self._stop.clear()
        self._early_stop.clear()

    def _outcome(self, e: Exception, session, alone: bool, restarts: int) -> str:
        """The status of a failed execution. `alone`: no other one ran at the same time; `restarts`: how often the
        engine had been restarted when it began."""
        if getattr(e, "time_limit_s", None):   # runner._TimeLimit
            return "timeout"
        if session in self._cancelled:
            return "cancelled"
        if not alone and len(self.conf.restarts()) > restarts:
            return "engine_restarted"
        kind = getattr(e, "error_kind", None)
        return kind if kind in ERROR_KINDS else "error"

    def execute(self, job: Job, level: str, scheduled: float | None = None, vu: int | None = None) -> dict:
        """`vu`: the virtual user of a closed loop."""
        start = time.time()
        ev: dict[str, Any] = {"level": level, "key": job.key, "group": job.group, "user": job.user,
                              "sched": round(scheduled, 3) if scheduled is not None else None,
                              "start": round(start, 3), "vu": vu}
        if scheduled is not None:
            ev["lag_ms"] = round((start - scheduled) * 1000, 1)
        ev.update(job.meta)
        if job.identity is not None and job.identity.source:
            ev["source"] = job.identity.source
        if self._stop.is_set():   # the level's drain timeout passed before this job could start
            ev.update({"status": "not_started", "end": ev["start"]})
            with self._lock:
                if len(self.events) < MAX_EVENTS:
                    self.events.append({k: v for k, v in ev.items() if v is not None})
            self._tell("finished", ev)
            return ev
        me = _Execution(ev)
        with self._lock:
            self._running.add(me)
            self._in_flight += 1
            self._started += 1
            alone, started = self._in_flight == 1, self._started
        if level != WARMUP:
            self._tell("started")
        restarts = len(self.conf.restarts())
        session = None
        try:
            session = self._session(job)
            with self._lock:
                self._active.add(session)
            wall, engine_wall, rows, qids, st, groups, tables = 0.0, 0.0, 0, [], {}, None, {}
            for stmt in job.statements:
                self._go_on(me, session)
                called = time.perf_counter()
                r = session.execute(stmt, fetch=False)
                took = (time.perf_counter() - called) * 1000
                wall += took if self._in_process else r.wall_ms
                engine_wall += r.wall_ms
                count = r.row_count if r.row_count is not None or r.rows is None else len(r.rows)
                rows = None if rows is None or count is None else rows + count
                if r.query_id:
                    qids.append(r.query_id)
                for k, v in (r.engine_stats or {}).items():
                    if isinstance(v, (int, float)):
                        st[k] = st.get(k, 0) + v
                for t in (r.engine_stats or {}).get("tables") or []:
                    add_table(tables, t.get("table"), t)
                rg = (getattr(session, "last_info", {}) or {}).get("resourceGroupId")
                groups = ".".join(rg) if isinstance(rg, list) else groups
            ev.update({"status": "ok", "wall_ms": round(wall, 1), "rows": rows, "query_ids": qids,
                       "engine_wall_ms": round(engine_wall, 1) if self._in_process else None,
                       "queued_ms": st.get("queued_ms"), "cpu_ms": st.get("total_cpu_ms"),
                       "peak_mem": st.get("peak_user_memory_reservation_bytes"),
                       "input_bytes": st.get("physical_input_bytes"), "spilled": st.get("spilled_bytes"),
                       "planning_ms": st.get("planning_ms"), "input_rows": st.get("physical_input_positions"),
                       # Iceberg scans of recent Trino versions: bytes read from the file system cache / storage
                       "cache_bytes": st.get("scan_bytes_read_cache"),
                       "storage_bytes": st.get("scan_bytes_read_storage"),
                       # where the wall time went, and what moved besides the scans
                       "rwait_ms": st.get("resource_waiting_ms"), "analysis_ms": st.get("analysis_ms"),
                       "exec_ms": st.get("execution_ms"), "read_ms": st.get("physical_input_read_ms"),
                       "net_bytes": st.get("internal_network_input_bytes"), "out_bytes": st.get("output_bytes"),
                       "drivers": st.get("total_drivers"), "tables": compact_tables(tables) or None})
            if groups:
                ev["resource_group"] = groups
        except Exception as e:  # noqa: BLE001 - a failing query is an event, not a harness failure
            msg, name, etype = _short_error(e)
            with self._lock:
                alone = alone and self._started == started
            ev.update({"status": self._outcome(e, session, alone, restarts), "error": msg, "error_name": name,
                       "error_type": etype, "wall_ms": round((time.time() - start) * 1000, 1)})
            qid = getattr(e, "query_id", None)
            if qid:
                ev["query_ids"] = [qid]
        finally:
            with self._lock:
                self._in_flight -= 1
                if session is not None:
                    self._active.discard(session)
        ev["end"] = round(time.time(), 3)
        ev = {k: v for k, v in ev.items() if v is not None}
        with self._lock:
            self._running.discard(me)
            if not me.late and len(self.events) < MAX_EVENTS:
                self.events.append(ev)
            if not me.late and level != WARMUP and self._stop_early_cfg[0] and self._stopped_early is None:
                self._level_total += 1
                if ev.get("status") != "ok":
                    self._level_not_ok += 1
                    if ev.get("status") == "rejected":
                        self._level_refused += 1
                _, share_limit, min_exec = self._stop_early_cfg
                if self._level_total >= min_exec and (self._level_not_ok / self._level_total) >= share_limit:
                    share_pct = (self._level_not_ok / self._level_total) * 100
                    what = "refused" if self._level_refused == self._level_not_ok else "refused or failed"
                    self._stopped_early = (
                        f"stopped early: {self._level_not_ok} of {self._level_total} statements {what} "
                        f"({share_pct:.1f}%, limit {share_limit * 100:.0f}%)"
                    )
                    self._early_stop.set()
        if me.late:
            if session is not None:
                try:
                    session.close()
                except Exception as e:  # noqa: BLE001
                    log.debug("session close: %s", e)
        elif level != WARMUP:
            self._tell("finished", ev)
        return ev

    def _go_on(self, me: _Execution, session) -> None:
        """Before each statement: a cancel that came while the session was opened did not reach the engine."""
        with self._lock:
            if self._stop.is_set() or me.late:
                self._cancelled.add(session)
                raise _Stopped("cancelled before the statement started")

    def _give_up(self) -> None:
        """Record what still runs as cancelled."""
        now, given_up = time.time(), []
        with self._lock:
            for x in self._running:
                if x.late:
                    continue
                x.late = True
                # a copy: the query's own thread may still write to it
                ev = {k: v for k, v in dict(x.ev).items() if v is not None}
                ev.update({"status": "cancelled", "error": "still ran after it was cancelled", "end": round(now, 3),
                           "wall_ms": round((now - ev["start"]) * 1000, 1)})
                given_up.append(ev)
            self.events += given_up[:max(0, MAX_EVENTS - len(self.events))]
        for ev in given_up:
            self._tell("finished", ev)

    def _late(self) -> set[_Execution]:
        with self._lock:
            return {x for x in self._running if x.late}

    def _tell(self, what: str, *args) -> None:
        if self.listener is None:
            return
        try:
            getattr(self.listener, what)(*args)
        except Exception as e:  # noqa: BLE001 - the live view never fails a query
            log.debug("listener %s: %s", what, e)

    def cancel_all(self) -> int:
        with self._lock:
            active = list(self._active)
            self._cancelled.update(active)
        for s in active:
            try:
                s.cancel()
            except Exception as e:  # noqa: BLE001 - the others are cancelled all the same
                log.warning("cancel failed: %s", mask_secrets(str(e))[:300])
        return len(active)

    def _cancel_running(self, running, wait) -> None:
        """Cancel until `running()` is false or CANCEL_FOR_S has passed: one cancel can come before the engine knows
        the statement. `wait(seconds)` returns earlier when all are done."""
        deadline = time.time() + CANCEL_FOR_S
        while running() and (left := deadline - time.time()) > 0:
            self.cancel_all()
            wait(min(left, CANCEL_AGAIN_S))

    # ------------------------------------------------------------ open loop (replay)
    def run_open(self, jobs: list[Job], level: str, speed: float = 1.0, drain_timeout: float = 600.0,
                 start_at: float | None = None) -> dict:
        """Start every job at start + job.at / speed. Returns the level record (start, end, scheduled)."""
        jobs = sorted(jobs, key=lambda j: j.at)
        t0 = start_at or (time.time() + 2.0)
        pool = ThreadPoolExecutor(max_workers=self.max_in_flight, thread_name_prefix="ldbench-replay")
        futures = []
        try:
            for j in jobs:
                due = t0 + j.at / speed
                wait = due - time.time()
                if wait > 0:
                    time.sleep(wait)
                futures.append(pool.submit(self.execute, j, level, due))
            last = time.time()
            deadline = last + drain_timeout
            for f in futures:
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                try:
                    f.result(timeout=remaining)
                except Exception as e:  # noqa: BLE001 - unfinished queries are cancelled below
                    log.debug("drain: %s", e)
            unfinished = sum(1 for f in futures if not f.done())
            if unfinished:
                log.warning("level %s: %d queries not finished after the drain timeout: cancelling", level, unfinished)
                self._stop.set()     # queued jobs record `not_started` instead of running
                self._cancel_running(lambda: not all(f.done() for f in futures), lambda s: wait_for(futures, s))
        finally:
            pool.shutdown(wait=True)
            self._end_level()
        return {"name": level, "start": round(t0, 3), "end": round(time.time(), 3), "jobs": len(jobs),
                "speed": speed, "drain_timeout_s": drain_timeout}

    # ------------------------------------------------------------ closed loop (load)
    def run_closed(self, streams: list[list[Job]], level: str, duration: float, ramp: float = 0.0,
                   think_time: float = 0.0, drain_timeout: float = 600.0, *,
                   stop_early: bool = False, stop_early_share: float = DEFAULT_STOP_EARLY_SHARE,
                   stop_early_min_executions: int = DEFAULT_STOP_EARLY_MIN_EXECUTIONS) -> dict:
        """One thread per stream (virtual user); each starts its next job until `duration` has passed. A query that
        does not end when it is cancelled is given up; the level, and each one that it still runs into, is disturbed.
        With `stop_early`, the level ends early once at least `stop_early_min_executions` statements finish and their
        refused/failed share reaches `stop_early_share`."""
        late = self._late()
        with self._lock:
            self._stop_early_cfg = (stop_early, stop_early_share, stop_early_min_executions)
            self._level_total = 0
            self._level_not_ok = 0
            self._level_refused = 0
            self._stopped_early = None
        self._early_stop.clear()
        t0 = time.time()
        end = t0 + ramp + duration
        n = len(streams)

        def user(i: int, stream: list[Job]) -> None:
            if ramp and n and self._early_stop.wait(ramp * i / n):
                return
            k = 0
            while time.time() < end and stream and not self._early_stop.is_set() and not self._stop.is_set():
                self.execute(stream[k % len(stream)], level, vu=i)
                k += 1
                if think_time and self._early_stop.wait(think_time):
                    break

        threads = [threading.Thread(target=user, args=(i, s), name=f"ldbench-user-{i}", daemon=True)
                   for i, s in enumerate(streams)]
        for t in threads:
            t.start()
        while time.time() < end and any(t.is_alive() for t in threads) and not self._early_stop.is_set():
            self._early_stop.wait(min(0.2, max(0.0, end - time.time())))
        drain_deadline = (time.time() if self._early_stop.is_set() else end) + drain_timeout
        for t in threads:
            t.join(timeout=max(0.0, drain_deadline - time.time()))
        if any(t.is_alive() for t in threads):
            log.warning("level %s: queries still running after the drain timeout: cancelling", level)
            self._stop.set()

            def wait(seconds: float) -> None:
                until = time.time() + seconds
                for t in threads:
                    t.join(timeout=max(0.0, until - time.time()))

            self._cancel_running(lambda: any(t.is_alive() for t in threads), wait)
            self._give_up()
            late |= self._late()
        stopped_early = self._stopped_early
        with self._lock:
            self._stop_early_cfg = (False, DEFAULT_STOP_EARLY_SHARE, DEFAULT_STOP_EARLY_MIN_EXECUTIONS)
        self._end_level()
        out = {"name": level, "users": n, "start": round(t0, 3), "measure_start": round(t0 + ramp, 3),
               "end": round(time.time(), 3), "duration_s": duration, "ramp_s": ramp, "think_time_s": think_time}
        if stopped_early:
            out["stopped_early"] = stopped_early
            log.warning("level %s: %s", level, stopped_early)
        if late:
            out["disturbed"] = ("1 query still ran after it was cancelled" if len(late) == 1 else
                                f"{len(late)} queries still ran after they were cancelled")
            log.warning("level %s: %s", level, out["disturbed"])
        return out


# ---------------------------------------------------------------- summaries
TABLE_KEYS = {"bytes": "b", "rows": "r", "read_ms": "ms", "cache_bytes": "c", "storage_bytes": "s"}
MAX_EVENT_TABLES = 12


def add_table(acc: dict, name: Any, t: dict) -> None:
    """Sum one scan's table stats (as engines report them: bytes, rows, read_ms, cache_bytes, storage_bytes)."""
    if not name:
        return
    cur = acc.setdefault(str(name), {})
    for k in TABLE_KEYS:
        v = t.get(k)
        if isinstance(v, (int, float)):
            cur[k] = cur.get(k, 0) + v


def compact_tables(acc: dict) -> list[dict]:
    """Per-table stats of one query, with short keys (t, b, r, ms, c, s) to keep events small."""
    rows = sorted(acc.items(), key=lambda kv: -(kv[1].get("bytes") or 0))[:MAX_EVENT_TABLES]
    return [{"t": name, **{TABLE_KEYS[k]: (round(v, 1) if isinstance(v, float) else v) for k, v in t.items()}}
            for name, t in rows]


def expand_tables(compact: Any) -> list[dict]:
    """The other way: [{t, b, r, ...}] -> [{table, bytes, rows, ...}]; ignores anything malformed."""
    back = {v: k for k, v in TABLE_KEYS.items()}
    out = []
    for t in compact if isinstance(compact, list) else []:
        if isinstance(t, dict) and t.get("t"):
            out.append({"table": str(t["t"]), **{back[k]: v for k, v in t.items()
                                                  if k in back and isinstance(v, (int, float))}})
    return out


PHASES = (("queued", "queued_ms"), ("resource_wait", "rwait_ms"), ("analysis", "analysis_ms"),
          ("planning", "planning_ms"), ("execution", "exec_ms"), ("reading", "read_ms"))
MAX_TABLE_ROWS = 40


def phases(events: list[dict], prefix: str = "") -> dict:
    """Where the wall time went: p50 / p95 / mean of each phase Trino reports (reading is summed over the scans,
    so it can exceed the wall time of a parallel query)."""
    out = {}
    for name, key in PHASES:
        lat = stats.latency([e[prefix + key] for e in events if isinstance(e.get(prefix + key), (int, float))])
        if lat:
            out[name] = {k: lat[k] for k in ("p50", "p95", "mean") if k in lat}
    return out


def table_breakdown(events: list[dict], field: str = "tables", top: int = MAX_TABLE_ROWS) -> list[dict]:
    """Per table, over the queries of a level: how many queries read it, the bytes and rows they read, the time
    reading, the bytes from the file system cache and from storage, and the p95 wall time of those queries."""
    acc: dict[str, dict] = {}
    walls: dict[str, list] = {}
    wall_key = "orig_wall_ms" if field.startswith("orig_") else "wall_ms"
    for e in events:
        for t in expand_tables(e.get(field)):
            cur = acc.setdefault(t["table"], {"table": t["table"], "queries": 0})
            cur["queries"] += 1
            for k in TABLE_KEYS:
                if isinstance(t.get(k), (int, float)):
                    cur[k] = cur.get(k, 0) + t[k]
            if isinstance(e.get(wall_key), (int, float)):
                walls.setdefault(t["table"], []).append(e[wall_key])
    total = sum(t.get("bytes") or 0 for t in acc.values()) or None
    rows = []
    for name, t in acc.items():
        lat = stats.latency(walls.get(name, []))
        hit = telemetry.cache_hit_ratio(t.get("cache_bytes"), t.get("storage_bytes"))
        catalog, _, rest = name.partition(".")
        rows.append({**{k: (round(v) if isinstance(v, float) else v) for k, v in t.items()},
                     "catalog": catalog, "schema": f"{catalog}.{rest.partition('.')[0]}" if rest else catalog,
                     "share": round((t.get("bytes") or 0) / total, 4) if total else None,
                     "cache_hit_ratio": hit, "wall_p95_ms": lat.get("p95") if lat else None})
    rows.sort(key=lambda r: (-(r.get("bytes") or 0), -r["queries"]))
    return [{k: v for k, v in r.items() if v is not None} for r in rows[:top]]


def original_summary(events: list[dict], level: dict) -> dict:
    """The same window as it originally ran (replay): from the audit table's statistics of each query."""
    ev = [e for e in events if "orig_state" in e and (e.get("copy") or 0) == 0]
    if not ev:
        return {}
    ok = [e for e in ev if str(e.get("orig_state")).upper() == "FINISHED" and not e.get("orig_error_name")]
    window = level.get("window_s") and level["window_s"] * (level.get("speed") or 1)
    out: dict[str, Any] = {"executions": len(ev), "ok": len(ok),
                           "success_rate": round(len(ok) / len(ev), 4),
                           "qps": round(len(ok) / window, 4) if window else None,
                           "wall_ms": stats.latency([e["orig_wall_ms"] for e in ok
                                                     if isinstance(e.get("orig_wall_ms"), (int, float))]),
                           "queued_ms": stats.latency([e["orig_queued_ms"] for e in ok
                                                       if isinstance(e.get("orig_queued_ms"), (int, float))]),
                           "cpu_ms_total": round(sum(e.get("orig_cpu_ms") or 0 for e in ok), 1) or None}
    for k in ("input_bytes", "input_rows", "cache_bytes", "storage_bytes", "net_bytes", "out_bytes", "read_ms"):
        vals = [e["orig_" + k] for e in ev if isinstance(e.get("orig_" + k), (int, float))]
        if vals:
            out[f"{k}_total"] = round(sum(vals))
    out["cache_hit_ratio"] = telemetry.cache_hit_ratio(out.get("cache_bytes_total"), out.get("storage_bytes_total"))
    out["phases"] = phases(ok, "orig_") or None
    out["tables"] = table_breakdown(ev, "orig_tables") or None
    return {k: v for k, v in out.items() if v is not None}


def between_queries(events: list[dict], think_time_s: float = 0.0) -> dict:
    """What a virtual user waits between two queries besides its think time: the start of the next query minus the end
    of the one before (`start` + `wall_ms`). Trino's statistics are fetched there, an engine in this process has
    nothing to fetch. `between_ms` is the median, `between_share` the part of the users' busy time."""
    users: dict[int, list[dict]] = {}
    for e in events:
        if e.get("vu") is not None and isinstance(e.get("wall_ms"), (int, float)):
            users.setdefault(e["vu"], []).append(e)
    gaps, walls = [], 0.0
    for ev in users.values():
        ev.sort(key=lambda e: e["start"])
        for a, b in itertools.pairwise(ev):
            gaps.append(max(0.0, (b["start"] - a["start"] - think_time_s) * 1000 - a["wall_ms"]))
            walls += a["wall_ms"]
    if not gaps:
        return {}
    busy = sum(gaps) + walls
    return {"between_ms": round(stats.percentile(sorted(gaps), 50), 1),
            "between_share": round(sum(gaps) / busy, 4) if busy else None}


def summarize_level(events: list[dict], level: dict, samples: list[dict] | None = None) -> dict:
    """What one level did: throughput, latency percentiles, failures, harness lag, cluster peaks."""
    ev = [e for e in events if e.get("level") == level["name"]]
    measured_from = level.get("measure_start", level["start"])
    measured = [e for e in ev if e["start"] >= measured_from]
    # If stop_early triggered and ramp events contributed to the level's execution count, summarize over all events
    # of the level from level["start"] so summary counts, refusal share, QPS span and stopped_early always agree.
    if level.get("stopped_early") and len(measured) < len(ev):
        measured_from = level["start"]
        measured = ev
    ok = [e for e in measured if e.get("status") == "ok"]
    # closed loop: the level's duration (or actual elapsed time if stopped early); open loop (replay): first to last
    if "users" in level:
        if level.get("stopped_early"):
            span = max(1e-9, level["end"] - measured_from)
        else:
            span = max(1e-9, level.get("duration_s") or (level["end"] - measured_from))
    else:
        span = max(1e-9, max((e["end"] for e in measured), default=0) - min((e["start"] for e in measured), default=0))
    by_status: dict[str, int] = {}
    for e in measured:
        by_status[e.get("status", "?")] = by_status.get(e.get("status", "?"), 0) + 1
    refused = by_status.get("rejected", 0)
    not_ok = len(measured) - len(ok)
    failed = max(0, not_ok - refused)
    cpu = [e["cpu_ms"] for e in ok if isinstance(e.get("cpu_ms"), (int, float))]
    partial: dict[str, dict[str, int]] = {}
    if 0 < len(cpu) < len(measured):
        partial["cpu_ms_total"] = {"covered": len(cpu), "total": len(measured)}
    out: dict[str, Any] = {
        "level": level["name"], "executions": len(measured), "ok": len(ok), "status": by_status,
        "success_rate": round(len(ok) / len(measured), 4) if measured else None,
        "qps": round(len(ok) / span, 4), "wall_ms": stats.latency([e["wall_ms"] for e in ok]),
        "queued_ms": stats.latency([e["queued_ms"] for e in ok if isinstance(e.get("queued_ms"), (int, float))]),
        "cpu_ms_total": round(sum(cpu), 1) if cpu else None,
        "lag_ms": stats.latency([e["lag_ms"] for e in measured if isinstance(e.get("lag_ms"), (int, float))]),
        "started_qps": round(len([e for e in measured if e.get("status") != "not_started"]) / span, 4),
        "span_s": round(span, 1), **between_queries(measured, level.get("think_time_s") or 0.0),
    }
    if refused > 0 and measured:
        out["refused"] = refused
        out["refused_share"] = round(refused / len(measured), 4)
    if failed > 0 and measured:
        out["failed"] = failed
        out["failed_share"] = round(failed / len(measured), 4)
    # data read by the queries (every finished one): input, and the bytes Iceberg scans read from the file system
    # cache and from storage (Trino versions that report them)
    for k in ("input_bytes", "input_rows", "cache_bytes", "storage_bytes", "spilled"):
        vals = [e[k] for e in measured if isinstance(e.get(k), (int, float))]
        if vals:
            tkey = f"{k}_total" if k != "spilled" else "spilled_bytes_total"
            out[tkey] = round(sum(vals))
            if len(vals) < len(measured):
                partial[tkey] = {"covered": len(vals), "total": len(measured)}
    hit = telemetry.cache_hit_ratio(out.get("cache_bytes_total"), out.get("storage_bytes_total"))
    if hit is not None:
        out["cache_hit_ratio"] = hit
    for k in ("net_bytes", "out_bytes", "read_ms"):
        vals = [e[k] for e in measured if isinstance(e.get(k), (int, float))]
        if vals:
            tkey = f"{k}_total"
            out[tkey] = round(sum(vals))
            if len(vals) < len(measured):
                partial[tkey] = {"covered": len(vals), "total": len(measured)}
    if partial:
        out["partial_totals"] = partial
    out["phases"] = phases(ok) or None
    out["tables"] = table_breakdown(measured) or None
    out["original"] = original_summary(measured, level) or None
    for k in ("users", "speed", "multiplier", "disturbed", "stopped_early", "skipped_users"):
        if k in level:
            out[k] = level[k]
    if samples:
        out["cluster"] = telemetry.window(samples, measured_from, level["end"])
    if ec := level.get("engine_cpu"):
        if ec.get("ok"):
            out["engine_cpu_ms_total"] = round(ec["engine_cpu_ms"], 1)
            # engine_cpu_ms spans the full level window [start, end] including ramp and drain,
            # so divide by all finished ok queries in that same window (not only post-ramp).
            all_ok_count = sum(1 for e in ev if e.get("status") == "ok")
            if all_ok_count:
                out["engine_cpu_ms_per_query"] = round(ec["engine_cpu_ms"] / all_ok_count, 3)
            if ec.get("by_role"):
                out["engine_cpu_by_role"] = ec["by_role"]
        else:
            out["engine_cpu_invalid"] = ec.get("reason") or "invalid"
    return {k: v for k, v in out.items() if v is not None}


def workload_id(kind: str, spec: dict) -> str:
    """Runs with the same workload id ran the same work and can be compared side by side."""
    return f"{kind}-{stable_hash(spec, 12)}"


def parse_distinct_users(value: Any) -> str | int:
    """How many distinct user names a load test's virtual users open sessions as:
    `"one"` (default: single shared login), `"per-user"` (one per virtual user), or an integer `N > 1`."""
    if isinstance(value, bool):
        raise ValueError("load.distinct_users must be 'one', 'per-user', or a positive integer")  # noqa: TRY004
    if value is None or value == "" or value == 1:
        return "one"
    if isinstance(value, int):
        if value < 1 or value > 1000:
            raise ValueError("load.distinct_users must be between 1 and 1000")
        return "one" if value == 1 else value
    text = str(value).strip().lower()
    if text in ("one", "single", "shared", "1"):
        return "one"
    if text in ("per-user", "per_user", "each"):
        return "per-user"
    try:
        n = int(text)
    except ValueError as e:
        raise ValueError(f"load.distinct_users must be 'one', 'per-user', or a positive integer, not {value!r}") from e
    if n < 1 or n > 1000:
        raise ValueError("load.distinct_users must be between 1 and 1000")
    return "one" if n == 1 else n


def virtual_user_name(vu: int, distinct_users: str | int) -> str | None:
    """The login name of virtual user `vu` (0-indexed), or None for the default shared login."""
    if distinct_users == "one":
        return None
    if distinct_users == "per-user":
        return f"ldbench_u{vu + 1}"
    return f"ldbench_u{(vu % int(distinct_users)) + 1}"


# ---------------------------------------------------------------- load mode
@dataclass
class LoadSpec:
    users: list[int]
    duration: float
    ramp: float
    think_time: float
    mix: dict[str, float]
    seed: int
    warmup: int
    drain_timeout: float
    max_in_flight: int
    distinct_users: str | int = "one"
    max_failure_share: float = DEFAULT_MAX_FAILURE_SHARE
    stop_early: bool = False
    stop_early_share: float = DEFAULT_STOP_EARLY_SHARE
    stop_early_min_executions: int = DEFAULT_STOP_EARLY_MIN_EXECUTIONS

    @classmethod
    def from_dict(cls, d: dict) -> LoadSpec:
        runconfig.check_keys(d, {f.name for f in fields(cls)} | {"preset"}, "the load section")
        if d.get("preset") and "users" not in d:   # requests record the name next to the settings they take from it
            raise ValueError("load.preset is only a label in a run config: write its settings (users, duration, ...)")
        users = d.get("users", [1, 4])
        users = [int(x) for x in (users if isinstance(users, list) else str(users).split(","))]
        if not users or any(u < 1 for u in users) or max(users) > 1000:
            raise ValueError("load.users must be between 1 and 1000")
        distinct = parse_distinct_users(d.get("distinct_users"))
        raw_max_fail = d.get("max_failure_share")
        max_fail = DEFAULT_MAX_FAILURE_SHARE if raw_max_fail is None else float(raw_max_fail)
        if isinstance(raw_max_fail, bool) or not 0.0 <= max_fail <= 1.0:
            raise ValueError("load.max_failure_share must be a number between 0 and 1")
        stop_early = bool(d.get("stop_early", False))
        raw_stop_share = d.get("stop_early_share")
        stop_share = DEFAULT_STOP_EARLY_SHARE if raw_stop_share is None else float(raw_stop_share)
        if isinstance(raw_stop_share, bool) or not 0.0 < stop_share <= 1.0:
            raise ValueError("load.stop_early_share must be a number > 0 and <= 1")
        raw_stop_min = d.get("stop_early_min_executions")
        stop_min = DEFAULT_STOP_EARLY_MIN_EXECUTIONS if raw_stop_min is None else int(raw_stop_min)
        if isinstance(raw_stop_min, bool) or stop_min < 1:
            raise ValueError("load.stop_early_min_executions must be at least 1")
        return cls(users=sorted(set(users)), duration=telemetry.seconds(d.get("duration", "2m")),
                   ramp=telemetry.seconds(d.get("ramp", "10s")), think_time=telemetry.seconds(d.get("think_time", 0)),
                   mix={str(k): float(v) for k, v in (d.get("mix") or {}).items()}, seed=int(d.get("seed", 1)),
                   warmup=int(d.get("warmup", 1)), drain_timeout=telemetry.seconds(d.get("drain_timeout", "10m")),
                   max_in_flight=int(d.get("max_in_flight", 256)), distinct_users=distinct,
                   max_failure_share=max_fail, stop_early=stop_early, stop_early_share=stop_share,
                   stop_early_min_executions=stop_min)


def _load_jobs(bench: benchmarks.Benchmark, sf: str, qids: list[str], engine: str,
               access: str | None) -> tuple[list[Job], dict[str, str]]:
    """The queries that a configuration can run as jobs, and why it leaves out the others."""
    jobs, left_out = [], {}
    for qid in qids:
        try:
            q = bench.query(qid, sf, engine)
        except benchmarks.TranslationError as e:
            left_out[qid] = mask_text(mask_secrets(str(e)))[:300]
            continue
        if q.requires and q.requires != runconfig.access_family(access):
            left_out[qid] = f"needs access control ({q.requires})"
        elif not all(READ_ONLY_STATEMENT.match(s) for s in q.statements):
            left_out[qid] = "has statements that change something (e.g. CREATE VIEW), which every user would repeat"
        else:
            jobs.append(Job(key=qid, statements=q.statements, group=qid, user=q.user))
    return jobs, left_out


def job_lists(cfg: runconfig.RunConfig) -> tuple[dict, list[dict], dict]:
    """What the users of each configuration run: ({(target, variant): jobs}, what is left out, additions to the
    workload id). ValueError for a load section or a mix that cannot run, before any engine starts.

    With Trino alone every configuration has its own list. With another engine all of them share the queries that every
    one can run, so that they do the same work. That list belongs to the workload id only when it is not the one a
    Trino run with the same settings has, so runs of the same work are found together."""
    spec, bench = LoadSpec.from_dict(cfg.raw.get("load") or {}), benchmarks.load(cfg.benchmark)

    def with_mix(lists: dict) -> dict:
        for js in lists.values():
            user_streams(js, 1, spec.seed, spec.mix, bench.name, bench.subsets, length=1)
        return lists

    jobs, left_out = {}, []
    for t, v in cfg.configurations():
        config_id = f"{t.name}/{v.name}"
        jobs[t.name, v.name], why = _load_jobs(bench, cfg.scale_factor, cfg.queries, t.engine, cfg.access_of(v))
        left_out += [{"query": q, "configuration": config_id, "reason": reason} for q, reason in why.items()]
    if {t.engine for t in cfg.targets} == {"trino"}:
        return with_mix(jobs), left_out, {}
    dropped = {x["query"] for x in left_out}
    common = [q for q in cfg.queries if q not in dropped]
    if not common:
        raise ValueError("no query runs on every configuration of this load test: "
                         + "; ".join(f"{x['query']} on {x['configuration']}: {x['reason']}" for x in left_out[:5]))
    trino = [[j.key for j in _load_jobs(bench, cfg.scale_factor, cfg.queries, "trino", mode)[0]]
             for mode in cfg.access_modes()]
    return (with_mix({c: [j for j in js if j.key not in dropped] for c, js in jobs.items()}), left_out,
            {} if all(ids == common for ids in trino) else {"common_queries": common})


def user_streams(jobs: list[Job], users: int, seed: int, mix: dict[str, float], bench_name: str,
                 subsets: dict | None = None, length: int = 500) -> list[list[Job]]:
    """Per virtual user a seeded sequence of jobs: without a mix a shuffled permutation of every query
    (repeated), with a mix weighted picks per selector: a tag (`tag:point-lookup: 80`), a named subset (`quick`)
    or query ids joined with `+` (`q01+q06`). A selector that matches none of the selected queries is an error."""
    by_id = {j.key: j for j in jobs}
    pools: list[tuple[float, list[Job]]] = []
    for sel, weight in mix.items():
        if sel.startswith("tag:"):
            ids = tags.tagged(bench_name, sel[4:])
        elif sel in (subsets or {}):
            ids = list(subsets[sel]["queries"])
        else:
            ids = [x.strip() for x in re.split(r"[+,]", sel) if x.strip()]
        pool = [by_id[i] for i in ids if i in by_id]
        if not pool:
            raise ValueError(f"load mix selector {sel!r} matches none of the selected queries {sorted(by_id)}")
        if weight > 0:
            pools.append((weight, pool))
    streams = []
    for u in range(users):
        rng = random.Random(f"{seed}/{u}")
        if pools:
            weights = [w for w, _ in pools]
            streams.append([rng.choice(rng.choices([p for _, p in pools], weights)[0]) for _ in range(length)])
        else:
            seq: list[Job] = []
            while len(seq) < length and jobs:
                perm = list(jobs)
                rng.shuffle(perm)
                seq += perm
            streams.append(seq[:length])
    return streams


def _restarts(conf, before: int, events: list[dict]) -> list[str]:
    """Why the engine restarted since it had been restarted `before` times. An engine may say it in the failed
    `events` only."""
    return conf.restarts()[before:] or (
        ["it did not say why"] if any(e.get("status") == "engine_restarted" for e in events) else [])


def _warm_up(driver: Driver, jobs: list[Job], passes: int, errors: dict[str, str],
             worked: set[str] | None = None) -> str | None:
    """Run every query `passes` times, one at a time: JIT, caches, metadata. A restart of the engine loses that, so
    the queries before it run once more, without the one that caused it. Returns why the engine is not warm for the
    next level: a second restart, or a query that fails now and `worked` before a restart (a set that is kept from
    one warmup of the engine to the next)."""
    worked = set() if worked is None else worked
    again, failed, disturbed = bool(worked), [], None
    todo, warmed, crashed = deque(j for _ in range(passes) for j in jobs), {}, set()
    while todo:
        job = todo.popleft()
        if job.key in crashed:
            continue
        before = len(driver.conf.restarts())
        ev = driver.execute(job, WARMUP)
        if ev.get("status") == "ok":
            worked.add(job.key)
        else:
            errors[job.key] = ev.get("error")
        restarts = _restarts(driver.conf, before, [ev])
        if restarts and crashed:
            disturbed = f"the engine restarted again during the warmup before this level: {'; '.join(restarts)}"
        elif ev.get("status") != "ok" and job.key in worked and (again or crashed) and job.key not in failed:
            failed.append(job.key)
        if not restarts:
            warmed[job.key] = job
            continue
        if not crashed:
            todo.extendleft(j for k, j in reversed(warmed.items()) if k != job.key)
        crashed.add(job.key)
    driver._end_level()
    if not failed:
        return disturbed
    why = f"the warmup before this level failed for queries that worked before the restart: {', '.join(failed)}"
    return f"{disturbed}; {why}" if disturbed else why


def run_load(cfg_dict: dict, output: Path, began: float | None = None) -> Path:
    """`began`: when the preparation of the run started (time.monotonic()), if that was before this call."""
    from . import runner

    times = timeuse.TimeUse(began)
    cfg = runconfig.from_dict(cfg_dict)
    need("concurrent_sessions", "load tests run", {t.name: t.engine for t in cfg.targets})
    spec = LoadSpec.from_dict(cfg.raw.get("load") or {})
    lists, left_out, also_in_id = job_lists(cfg)
    for x in left_out:
        log.warning("left out: %s, which %s cannot run: %s", x["query"], x["configuration"], x["reason"])
    bench, resolved, manifests = runner.prepare(cfg)
    started = time.time()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)) + "-" + stable_hash(cfg.raw, 6)
    tele = runner._telemetry_setting(cfg.raw.get("telemetry", True)) or {"interval": "5s"}
    wid_extra = dict(also_in_id)
    if spec.distinct_users != "one":
        wid_extra["distinct_users"] = spec.distinct_users
    wid = workload_id("load", {"benchmark": bench.name, "sf": cfg.scale_factor, "layouts": cfg.layouts,
                               "queries": cfg.queries, "mix": spec.mix, "users": spec.users,
                               "duration": spec.duration, "ramp": spec.ramp, "think": spec.think_time,
                               "seed": spec.seed, **wid_extra})
    configurations: dict[str, dict] = {}
    per_config: dict[str, dict] = {}
    multi_layout = len(cfg.layouts) > 1
    plan = [(tv, lay) for tv in cfg.configurations() for lay in cfg.layouts]
    prog = progress.get()   # a load test counts levels (user counts) per configuration and round
    prog.plan(len(plan) * cfg.rounds * len(spec.users), cfg.rounds, len(plan))
    prog.phase("measuring", "load test")
    round_orders: list[dict[str, Any]] = []
    for rnd in range(cfg.rounds):
        order = (list(reversed(list(enumerate(plan))))
                 if (cfg.reverse_rounds and rnd % 2 == 1) else list(enumerate(plan)))
        round_orders.append({
            "round": rnd,
            "order": [f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "") for _, ((t, v), lay) in order],
        })
        for step, (_i, ((t, v), lay)) in enumerate(order):
            config_id = f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "")
            mode = cfg.access_of(v)
            res = t.resources if t.resources is not None else cfg.resources
            prog.at(round=rnd + 1, configuration=config_id, index=step + 1)
            levels_left = len(spec.users)
            jobs = lists[t.name, v.name]
            if not jobs:
                log.error("%s: no query can run under load (see what is left out above)", config_id)
                prog.advance(levels_left)
                continue
            log.info("load round %d/%d: %s, users %s, %s per level", rnd + 1, cfg.rounds, config_id, spec.users,
                     f"{spec.duration:.0f}s")
            clock = times.next(config_id, rnd, t.cluster or cfg.cluster, res)
            try:
                with runner.open_configuration(config_id, t, v, resolved[t.name], bench, t.cluster or cfg.cluster,
                                               res, cfg.timeout, manifests[lay]["schema"], mode, layout=lay,
                                               telemetry={**tele, "harness": True},
                                               cluster_profile={"annotations": cfg.raw.get("annotations")},
                                               setting_sources=cfg.setting_sources) as conf:
                    clock.switch("other")
                    runner._keep_restarts(conf.record, configurations.get(config_id))
                    configurations[config_id] = conf.record
                    out = per_config.setdefault(config_id, {"levels": [], "events": [], "warmup_errors": {}})
                    live_stats = live.LiveStats(sampler=conf.sampler)   # progress counts levels here, not queries
                    driver = Driver(conf, max_in_flight=spec.max_in_flight, listener=live_stats)
                    try:
                        worked: set[str] = set()
                        with clock.part("warmup"):
                            disturbed = _warm_up(driver, jobs, spec.warmup, out["warmup_errors"], worked)
                        with live.Publisher(live_stats, prog):
                            for li, users in enumerate(spec.users):
                                name = f"r{rnd}-u{users}" if cfg.rounds > 1 else f"u{users}"
                                streams = user_streams(jobs, users, spec.seed, spec.mix, bench.name, bench.subsets)
                                if spec.distinct_users != "one":
                                    streams = [
                                        [replace(j, user=virtual_user_name(vu, spec.distinct_users))
                                         if j.user is None else j for j in s]
                                        for vu, s in enumerate(streams)
                                    ]
                                log.info("  level %s: %d users", name, users)
                                live_stats.level(name, 0, index=li + 1, levels=len(spec.users), users=users,
                                                 round=rnd + 1, expected_s=spec.ramp + spec.duration)
                                restarts, first = len(conf.restarts()), len(driver.events)
                                cpu_before = conf.cpu_meter.sample() if conf.cpu_meter else None
                                with clock.part("ramp"):
                                    level = driver.run_closed(
                                        streams, name, spec.duration, spec.ramp, spec.think_time, spec.drain_timeout,
                                        stop_early=spec.stop_early, stop_early_share=spec.stop_early_share,
                                        stop_early_min_executions=spec.stop_early_min_executions)
                                    clock.switch("measured", spec.ramp)
                                    clock.switch("drain", spec.duration)
                                if cpu_before is not None and conf.cpu_meter is not None:
                                    cpu_after = conf.cpu_meter.sample()
                                    level["engine_cpu"] = conf.cpu_meter.diff(cpu_before, cpu_after)
                                    if not level["engine_cpu"]["ok"]:
                                        log.warning("  level %s engine CPU invalid: %s", name,
                                                    level["engine_cpu"]["reason"])
                                level["round"] = rnd
                                restarted = _restarts(conf, restarts, driver.events[first:])
                                why = [disturbed, level.get("disturbed")]
                                if restarted:
                                    why.append(f"the engine restarted during this level: {'; '.join(restarted)}")
                                if disturbed := "; ".join(x for x in why if x):
                                    level["disturbed"] = mask_text(mask_secrets(disturbed))[:1000]
                                    log.warning("  level %s: %s", name, level["disturbed"])
                                if level.get("stopped_early"):
                                    skipped = spec.users[li + 1:]
                                    if skipped:
                                        level["skipped_users"] = skipped
                                        log.warning("  level %s: skipping higher user levels %s", name, skipped)
                                    out["levels"].append(level)
                                    prog.advance(levels_left)
                                    levels_left = 0
                                    break
                                out["levels"].append(level)
                                levels_left -= 1
                                prog.advance(1)
                                disturbed = None
                                if restarted and li + 1 < len(spec.users):
                                    with clock.part("warmup"):
                                        disturbed = _warm_up(driver, jobs, spec.warmup, out["warmup_errors"],
                                                             worked)
                    finally:   # finished levels keep their events when a later one fails
                        out["events"] += [e for e in driver.events if e["level"] != WARMUP]
                        clock.switch("stop")
            except Exception:  # noqa: BLE001
                error = mask_text(mask_secrets(traceback.format_exc()))
                log.error("load of %s failed:\n%s", config_id, error)
                configurations.setdefault(config_id, {"id": config_id, "target": t.name, "variant": v.name,
                                                      "layout": lay, "start_error": error[-2000:]})
                prog.advance(levels_left)
                continue
            finally:
                times.done()
            out["telemetry"] = out.get("telemetry", []) + conf.telemetry
            out["telemetry_info"] = conf.telemetry_info
    for config_id, why in runner.tables_changed(configurations, manifests).items():
        for level in per_config.get(config_id, {}).get("levels", []):
            level["disturbed"] = "; ".join(x for x in (level.get("disturbed"), why) if x)
    for out in per_config.values():
        out["summary"] = [summarize_level(out["events"], lv, out.get("telemetry")) for lv in out["levels"]]
        out["groups"] = sqlgroups.aggregate(out["events"], key="group")
    results = {
        "schema_version": runner.RESULTS_SCHEMA_VERSION,
        "run_id": run_id,
        "name": cfg.name,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "duration_seconds": round(time.time() - started, 1),
        "harness": runner._harness_info(),
        "machine": runner.describe_machine(cfg, next(iter(configurations.values()), None)),
        "benchmark": benchmarks.result_metadata(bench, cfg.scale_factor, cfg.layouts, cfg.queries),
        **({"dataset": runner._dataset_summary(manifests[cfg.layouts[0]]),
            "datasets": {lay: runner._dataset_summary(m) for lay, m in manifests.items()}}
           if manifests and cfg.layouts and cfg.layouts[0] in manifests else {}),
        "settings": {"warmup": spec.warmup, "repetitions": 0, "rounds": cfg.rounds,
                     "reverse_rounds": cfg.reverse_rounds, "timeout": cfg.timeout,
                     "resources": cfg.resources, "cluster": mask_tree(cfg.cluster), "queries": cfg.queries},
        "rounds": round_orders,
        "run_config": {**mask_tree(cfg.raw), "kind": "load"},
        "workload_id": wid,
        "load": {**spec.__dict__, "queries": [j for j in cfg.queries], **({"left_out": left_out} if left_out else {})},
        "annotations": mask_tree(cfg.raw.get("annotations") or {}),
        "configurations": list(configurations.values()),
        "load_results": per_config,
        "queries": [],
        "sql_sha256": {qid: sha256_text(bench.query(qid, cfg.scale_factor).sql)[:16] for qid in cfg.queries},
    }
    return runner.write_result(output, results, times)[0]
