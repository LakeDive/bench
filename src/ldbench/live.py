"""The live view of a running load test or replay: what the current level is doing right now.

`LiveStats` listens to the driver (`load.Driver(listener=...)`): every query that starts and every event that is
recorded. Together with the newest telemetry sample of the configuration it gives, every few seconds, a small
snapshot that the progress record carries (`Progress.live`) to the progress file, the LakeDive server, the issue
comment and the MCP server:

* the level: name, how many of its queries are planned, started, finished and in flight, by status;
* throughput: queries per second over the last minute and since the level started, and the harness lag;
* latency of the queries that finished in the last minute: wall p50 / p95, queued p95;
* data: input bytes and rows, CPU time, and bytes read from the file system cache and from storage;
* the cluster from telemetry: running, queued and blocked queries, CPU, heap, memory pool, splits, and the
  cache's hit ratio since the level started (JMX);
* every resource group (top MAX_GROUPS by activity): running and queued now (telemetry), finished and failed
  queries, and their queued time (average, p95);
* a short series of the level so far (SERIES_POINTS buckets): QPS, running, queued, wall p95.

The snapshot holds only numbers and short names, so it stays well under the server's size limit, and readers
sanitize it again (`progress.sanitize_live`, the MCP server's `sanitizeLive`).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from . import stats
from .telemetry import cache_hit_ratio

RECENT_S = 60.0        # the "now" window for QPS and latency
MAX_GROUPS = 12
SERIES_POINTS = 40
STATUSES = ("ok", "error", "timeout", "rejected", "cancelled", "not_started")


def _r(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(float(v), digits)


class LiveStats:
    def __init__(self, sampler=None, clock=time.time, progress=None):
        """`progress`: advanced by one for every finished (or never started) query."""
        self.sampler = sampler
        self.clock = clock
        self.progress = progress
        self._lock = threading.Lock()
        self.level_name: str | None = None
        self._reset()

    def _reset(self) -> None:
        self.level_start = self.clock()
        self.meta: dict[str, Any] = {}
        self.planned = 0
        self.started_n = 0
        self.finished_n = 0
        self.in_flight = 0
        self.status: dict[str, int] = {}
        self.recent: deque[dict] = deque()          # events that ended in the last RECENT_S
        self.totals = {"cpu_ms": 0.0, "input_bytes": 0.0, "input_rows": 0.0, "cache_bytes": 0.0,
                       "storage_bytes": 0.0}
        self.cache_reported = False     # no hit ratio where nothing says anything about a cache
        self.groups: dict[str, dict] = {}
        self.buckets: dict[int, dict] = {}
        self.lags: deque[float] = deque(maxlen=500)
        self.base_sample: dict | None = None

    # ------------------------------------------------------------ driver events
    def level(self, name: str, planned: int, **meta: Any) -> None:
        """A new level starts: `planned` queries; meta: index, levels, speed, multiplier, window_from, window_to."""
        with self._lock:
            self.level_name = name
            self._reset()
            self.planned = int(planned)
            self.meta = {k: v for k, v in meta.items() if v is not None}
            self.base_sample = self._sample()

    def started(self) -> None:
        with self._lock:
            self.started_n += 1
            self.in_flight += 1

    def finished(self, ev: dict) -> None:
        now = self.clock()
        if self.progress is not None:
            self.progress.advance(1)
        with self._lock:
            if ev.get("level") != self.level_name:
                return
            st = ev.get("status") if ev.get("status") in STATUSES else "error"
            if st != "not_started":
                self.in_flight = max(0, self.in_flight - 1)
            self.finished_n += 1
            self.status[st] = self.status.get(st, 0) + 1
            self.recent.append({"end": now, "wall": ev.get("wall_ms"), "queued": ev.get("queued_ms"), "status": st})
            if isinstance(ev.get("lag_ms"), (int, float)):
                self.lags.append(ev["lag_ms"])
            for k in self.totals:
                v = ev.get(k)
                if isinstance(v, (int, float)):
                    self.totals[k] += v
                    self.cache_reported |= k == "cache_bytes"
            g = ev.get("resource_group") or ev.get("orig_resource_group")
            if g and st != "not_started":
                cur = self.groups.setdefault(str(g), {"finished": 0, "failed": 0, "queued": deque(maxlen=500)})
                cur["finished"] += 1
                if st != "ok":
                    cur["failed"] += 1
                if isinstance(ev.get("queued_ms"), (int, float)):
                    cur["queued"].append(ev["queued_ms"])
            b = self.buckets.setdefault(self._bucket(now), {"n": 0, "walls": []})
            b["n"] += 1
            if st == "ok" and isinstance(ev.get("wall_ms"), (int, float)):
                b["walls"].append(ev["wall_ms"])

    # ------------------------------------------------------------ snapshot
    def _bucket_size(self) -> float:
        """Seconds per series point: the level's expected length over SERIES_POINTS (at least 5 s)."""
        length = self.meta.get("expected_s") or 600
        return max(5.0, float(length) / SERIES_POINTS)

    def _bucket(self, t: float) -> int:
        return int(max(0.0, t - self.level_start) // self._bucket_size())

    def _sample(self) -> dict | None:
        samples = getattr(self.sampler, "samples", None)
        return samples[-1] if samples else None

    def snapshot(self) -> dict[str, Any] | None:
        now = self.clock()
        with self._lock:
            if self.level_name is None:
                return None
            while self.recent and self.recent[0]["end"] < now - RECENT_S:
                self.recent.popleft()
            elapsed = max(now - self.level_start, 0.001)
            span = min(RECENT_S, elapsed)
            walls = sorted(e["wall"] for e in self.recent if e["status"] == "ok" and isinstance(e["wall"], (int, float)))
            queued = sorted(e["queued"] for e in self.recent if isinstance(e["queued"], (int, float)))
            done = self.finished_n - self.status.get("not_started", 0)
            out: dict[str, Any] = {
                "level": self.level_name, **{k: v for k, v in self.meta.items() if k != "expected_s"},
                "level_elapsed_seconds": int(elapsed), "planned": self.planned, "started": self.started_n,
                "finished": self.finished_n, "in_flight": self.in_flight,
                "status": {k: v for k, v in self.status.items() if v},
                "qps": _r(sum(1 for e in self.recent if e["status"] != "not_started") / span, 2),
                "qps_avg": _r(done / elapsed, 2),
                "wall_p50_ms": _r(stats.percentile(walls, 50)) if walls else None,
                "wall_p95_ms": _r(stats.percentile(walls, 95)) if walls else None,
                "queued_p95_ms": _r(stats.percentile(queued, 95)) if queued else None,
                "lag_p95_ms": _r(stats.percentile(sorted(self.lags), 95)) if self.lags else None,
                **{k: round(v) for k, v in self.totals.items()},
                "cache_hit_ratio": cache_hit_ratio(self.totals["cache_bytes"] if self.cache_reported else None,
                                                   self.totals["storage_bytes"]),
            }
            sample = self._sample()
            cluster = self._cluster(sample, now)
            if cluster:
                out["cluster"] = cluster
            out["groups"] = self._groups(sample)
            out["series"] = self._series(now)
        return {k: v for k, v in out.items() if v is not None}

    def _cluster(self, s: dict | None, now: float) -> dict[str, Any]:
        if not s:
            return {}
        c = {"running": s.get("running"), "queued": s.get("queued"), "blocked": s.get("blocked"),
             "nodes": s.get("nodes"), "cpu_load": s.get("cpu_load"), "cpu_load_max": s.get("cpu_load_max"),
             "heap_frac": s.get("heap_used_max_frac"), "pool_frac": s.get("pool_reserved_max_frac"),
             "memory_bytes": s.get("cluster_total_memory_bytes"), "running_splits": s.get("running_splits"),
             "sample_age_seconds": int(max(0.0, now - s.get("ts", now)))}
        base = self.base_sample or {}
        cached = _delta(s, base, "cache_read_bytes_total")
        external = _delta(s, base, "external_read_bytes_total")
        c["cache_read_bytes"], c["external_read_bytes"] = cached, external
        c["cache_hit_ratio"] = cache_hit_ratio(cached, external)
        c["memory_cache_hits"] = _delta(s, base, "memory_cache_hits_total")
        c["memory_cache_misses"] = _delta(s, base, "memory_cache_misses_total")
        return {k: v for k, v in c.items() if v is not None}

    def _groups(self, s: dict | None) -> list[dict]:
        now_groups = (s or {}).get("groups") or {}
        names = set(now_groups) | set(self.groups)
        rows = []
        for g in names:
            running, queued = (now_groups.get(g) or [None, None])[:2]
            ev = self.groups.get(g) or {}
            q = sorted(ev.get("queued") or [])
            rows.append({"name": g, "running": running, "queued": queued, "finished": ev.get("finished", 0),
                         "failed": ev.get("failed", 0),
                         "wait_avg_ms": _r(sum(q) / len(q)) if q else None,
                         "wait_p95_ms": _r(stats.percentile(q, 95)) if q else None})
        rows.sort(key=lambda r: (-(r["running"] or 0) - (r["queued"] or 0), -r["finished"], r["name"]))
        return [{k: v for k, v in r.items() if v is not None} for r in rows[:MAX_GROUPS]]

    def _series(self, now: float) -> dict[str, Any]:
        size = self._bucket_size()
        last = self._bucket(now)
        samples = getattr(self.sampler, "samples", None) or []
        tel: dict[int, dict] = {}
        for s in samples[-400:]:
            if s.get("ts", 0) >= self.level_start:
                tel[self._bucket(s["ts"])] = s
        first = max(0, last - SERIES_POINTS + 1)
        out: dict[str, list] = {"t": [], "qps": [], "running": [], "queued": [], "wall_p95_ms": []}
        for b in range(first, last + 1):
            bk = self.buckets.get(b) or {"n": 0, "walls": []}
            width = min(size, max(now - self.level_start - b * size, 0.001))
            out["t"].append(int(b * size))
            out["qps"].append(_r(bk["n"] / width, 2))
            s = tel.get(b) or {}
            out["running"].append(s.get("running"))
            out["queued"].append(s.get("queued"))
            out["wall_p95_ms"].append(_r(stats.percentile(sorted(bk["walls"]), 95)) if bk["walls"] else None)
        return {"bucket_seconds": round(size, 1), **out}


def _delta(s: dict, base: dict, key: str) -> float | None:
    a, b = s.get(key), base.get(key)
    if not isinstance(a, (int, float)):
        return None
    return round(a - (b if isinstance(b, (int, float)) else 0.0))


class Publisher:
    """Hands the live snapshot to the progress record every `every` seconds from a background thread."""

    def __init__(self, live: LiveStats, progress, every: float = 5.0):
        self.live, self.progress, self.every = live, progress, every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="ldbench-live", daemon=True)

    def __enter__(self) -> Publisher:  # noqa: PYI034
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=10)
        self.publish()

    def publish(self) -> None:
        try:
            snap = self.live.snapshot()
            if snap is not None:
                self.progress.live(snap)
        except Exception as e:  # noqa: BLE001 - the live view never fails a run
            from .util import log

            log.debug("live snapshot: %s", e)

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            self.publish()
