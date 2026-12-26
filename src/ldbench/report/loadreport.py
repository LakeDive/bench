"""Reports of load and replay runs: one run, or every run of the same workload side by side.

Every (run, configuration) pair is one column. Per level (users, or speed x multiplier): throughput, latency
percentiles with intervals, queue time, failures, harness lag and cluster peaks from telemetry. Replay runs add
the comparison with the original executions; all runs list the SQL groups that cost the most, and the cluster
profile fields that differ between the columns.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from .. import attributes, clusterprofile, command_cluster, sqlgroups, stats, telemetry, timeuse
from ..util import read_json, result_file
from . import (
    config_diff,
    engine_notes,
    fairness_markdown,
    fairness_warnings,
    fmt_bytes,
    fmt_ms,
    setting_source_rows,
    setting_sources_markdown,
)

MAX_GROUPS = 15
DEFAULT_MAX_FAILURE_SHARE = 0.05
# others by their name; web/bench/src/loadCompare.ts has the same
ENGINE_LABELS = {"trino": "Trino", "duckdb": "DuckDB", "datafusion": "DataFusion"}


_PARTIAL_LABELS = {
    "cpu_ms_total": "CPU",
    "input_bytes_total": "data read",
    "input_rows_total": "rows read",
    "cache_bytes_total": "cache read",
    "storage_bytes_total": "storage read",
    "spilled_bytes_total": "spilled",
    "net_bytes_total": "network bytes",
    "out_bytes_total": "output bytes",
    "read_ms_total": "read time",
}


def _max_failure_share(results: list[dict]) -> float:
    vals = [float(v) for r in results
            if isinstance((v := (r.get("load") or {}).get("max_failure_share")), (int, float))
            and not isinstance(v, bool)]
    return min(vals) if vals else DEFAULT_MAX_FAILURE_SHARE


def failure_stats(s: dict | None) -> tuple[int, int, int, int, float, float, float]:
    """(executions, ok, refused, failed, refused_share, failed_share, not_ok_share) of a level summary."""
    if not s:
        return 0, 0, 0, 0, 0.0, 0.0, 0.0
    executions = int(s.get("executions") or 0)
    ok = int(s["ok"]) if s.get("ok") is not None else executions
    st = s.get("status") or {}
    refused = int(s["refused"]) if s.get("refused") is not None else int(st.get("rejected") or 0)
    not_ok = max(0, executions - ok)
    failed = int(s["failed"]) if s.get("failed") is not None else max(0, not_ok - refused)
    if executions <= 0:
        return 0, 0, 0, 0, 0.0, 0.0, 0.0
    return (executions, ok, refused, failed,
            refused / executions, failed / executions, not_ok / executions)


def failure_incomparable(s: dict | None, threshold: float | None = DEFAULT_MAX_FAILURE_SHARE) -> str | None:
    """Why a level's latency is not comparable because too many statements were refused or failed."""
    if threshold is None:
        return None
    executions, _ok, refused, failed, r_share, f_share, not_ok_share = failure_stats(s)
    if executions <= 0 or not_ok_share <= threshold:
        return None
    limit_pct = f"{threshold * 100:g}%"
    if refused and failed:
        return (f"{refused} of {executions} refused ({r_share * 100:.1f}%) and "
                f"{failed} failed ({f_share * 100:.1f}%) — exceeds {limit_pct} limit")
    if refused:
        return f"{refused} of {executions} refused ({r_share * 100:.1f}%) — exceeds {limit_pct} limit"
    return f"{failed} of {executions} failed ({f_share * 100:.1f}%) — exceeds {limit_pct} limit"


def format_refusals(s: dict | None) -> str:
    """Refused and failed counts with shares for a level summary cell."""
    executions, _ok, refused, failed, r_share, f_share, _ = failure_stats(s)
    if executions <= 0 or (refused == 0 and failed == 0):
        return "0"
    parts = []
    if refused:
        parts.append(f"{refused} refused ({r_share * 100:.1f}%)")
    if failed:
        parts.append(f"{failed} failed ({f_share * 100:.1f}%)")
    return ", ".join(parts)


def format_partial(d: dict | None, key: str) -> str:
    pt = ((d or {}).get("partial_totals") or {}).get(key)
    if not pt:
        return ""
    return f" ({pt['covered']}/{pt['total']})"


def is_load(result: dict) -> bool:
    return (result.get("run_config") or {}).get("kind") in ("load", "replay")


def _short(run_id: str) -> str:
    return run_id.split("-")[0][4:13]   # MMDDTHHMM


def engine_label(engine: str | None) -> str:
    name = engine or "trino"   # results from before other engines existed do not say it
    return ENGINE_LABELS.get(name, name)


def entries(results: list[dict]) -> list[dict]:
    multi = len(results) > 1
    out = []
    for r in results:
        configs = {c["id"]: c for c in r.get("configurations", [])}
        ann = r.get("annotations") or {}
        plain, _ = attributes.split(ann.get("labels"))
        attrs = attributes.of(ann)
        several = len(r.get("load_results") or {}) > 1
        for cid, res in (r.get("load_results") or {}).items():
            c = configs.get(cid, {})
            if multi:   # runs are told apart by time and name or labels, configurations by id
                tag = ann.get("name") or "+".join(plain) or " ".join(f"{k}={v}" for k, v in attrs.items()) or None
                parts = [_short(r["run_id"]), tag, cid if several or not tag else None]
                label = " ".join(p for p in parts if p)
            else:
                label = cid
            out.append({"run_id": r["run_id"], "run_name": r.get("name"), "config_id": cid, "label": label,
                        "kind": (r.get("run_config") or {}).get("kind"), "version": c.get("version"),
                        "engine": c.get("engine") or "trino",
                        "client": (c.get("effective_config") or {}).get("client"),
                        "labels": plain, "attributes": attrs, "notes": ann.get("notes"),
                        "started_at": r["started_at"],
                        "summary": res.get("summary") or [], "groups": res.get("groups") or [],
                        "levels": res.get("levels") or [], "events": res.get("events") or [],
                        "telemetry": res.get("telemetry") or [], "compare": res.get("compare"),
                        "skipped": res.get("skipped"), "config": c, "workload_id": r.get("workload_id"),
                        "profile": c.get("cluster_profile"), "templates": r.get("sql_templates") or {},
                        "source": r.get("replay"), "warmup_errors": res.get("warmup_errors")})
    return out


def _n(v: float | None) -> str:
    return "–" if v is None else f"{v:,.0f}"


def _f(v: float | None) -> str:
    return "–" if v is None else f"{v:,.1f}"


def _pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.0f}%"


def _ci(lat: dict | None, p: int) -> str:
    if not lat:
        return "–"
    s = fmt_ms(lat.get(f"p{p}"))
    ci = lat.get(f"p{p}_ci")
    return s + (f" [{fmt_ms(ci[0])}, {fmt_ms(ci[1])}]" if ci else "")


def _level_label(s: dict) -> str:
    rnd_prefix = ""
    lv = str(s.get("level") or "")
    m = re.match(r"^r(\d+)-", lv)
    if m:
        rnd_prefix = f"Round {int(m.group(1)) + 1}, "
    elif isinstance(s.get("round"), int):
        rnd_prefix = f"Round {s['round'] + 1}, "
    if "users" in s:
        return f"{rnd_prefix}{s['users']} users"
    return f"{rnd_prefix}speed {s.get('speed', 1)}x, multiplier {s.get('multiplier', 1)}x"


def level_rows(es: list[dict]) -> list[dict]:
    """[{level, cells: {label: summary}}] in the order of the first entry's levels."""
    order: list[str] = []
    for e in es:
        for s in e["summary"]:
            if s["level"] not in order:
                order.append(s["level"])
    rows = []
    for lv in order:
        cells = {e["label"]: next((s for s in e["summary"] if s["level"] == lv), None) for e in es}
        first = next((c for c in cells.values() if c), {})
        rows.append({"level": lv, "title": _level_label(first), "cells": cells})
    return rows


def verdict(s: dict, compare: dict | None = None,
            max_failure_share: float | None = DEFAULT_MAX_FAILURE_SHARE) -> list[str]:
    """Why a level did or did not hold: the rules of docs/how-to.md (load and replay)."""
    notes = [f"not comparable: {s['disturbed']}"] if s.get("disturbed") else []
    if not compare and (why := failure_incomparable(s, max_failure_share)):
        notes.append(f"not comparable: {why}")
    if s.get("stopped_early"):
        msg = s["stopped_early"]
        if s.get("skipped_users"):
            msg += f"; skipped higher user levels: {', '.join(str(u) for u in s['skipped_users'])}"
        notes.append(msg)
    if compare:   # replay: queries that failed originally are expected to fail again
        if compare.get("newly_failed"):
            notes.append(f"{compare['newly_failed']} queries failed that succeeded originally")
    elif s.get("success_rate") is not None and s["success_rate"] < 0.99:
        notes.append(f"only {s['success_rate'] * 100:.1f}% of the queries succeeded")
    st = s.get("status") or {}
    if st.get("rejected"):
        notes.append(f"{st['rejected']} rejected (queue full or out of memory)")
    if st.get("timeout"):
        notes.append(f"{st['timeout']} timed out")
    if st.get("engine_restarted"):
        notes.append(f"{st['engine_restarted']} failed because the engine restarted while they ran")
    if st.get("not_started") or st.get("cancelled"):
        notes.append(f"{st.get('not_started', 0)} never started and {st.get('cancelled', 0)} were cancelled at the "
                     "drain timeout (the cluster or the harness, see lag and max_in_flight, could not keep up)")
    if pt := s.get("partial_totals"):
        parts = [f"{_PARTIAL_LABELS.get(k, k)} covers {v['covered']}/{v['total']} executions"
                 for k, v in pt.items()]
        notes.append("partial totals: " + ", ".join(parts))
    lag = (s.get("lag_ms") or {}).get("p95")
    if lag is not None and lag > 1000:
        notes.append(f"harness start lag p95 {fmt_ms(lag)}: the load generator was the limit, not the cluster")
    q, w = (s.get("queued_ms") or {}).get("p95"), (s.get("wall_ms") or {}).get("p95")
    if q and w and q > 0.25 * w:
        ex = ((s.get("phases") or {}).get("execution") or {}).get("p95")
        notes.append(f"queries waited in the queue: queued p95 {fmt_ms(q)} of wall p95 {fmt_ms(w)}"
                     + (f"; execution itself took p95 {fmt_ms(ex)}" if ex else ""))
    cl = s.get("cluster") or {}
    if (cl.get("peak_heap_frac") or 0) > 0.9:
        notes.append(f"heap reached {_pct(cl['peak_heap_frac'])} on a node")
    if cl.get("killed_oom"):
        notes.append(f"{cl['killed_oom']:.0f} queries killed for memory")
    if compare and compare.get("wall_ratio", {}).get("p50") and compare["wall_ratio"]["p50"] > 1.2:
        notes.append(f"the median query took {compare['wall_ratio']['p50']:.2f}x its own original time")
    if compare and compare.get("note"):
        notes.append(compare["note"])
    return notes


def _reported(events: list[dict], keys: tuple[str, ...], prefix: str = "") -> set[str]:
    """The numbers that at least one of the events has. The others are left out, never shown as 0."""
    return {k for k in keys if any(isinstance(ev.get(prefix + k), (int, float)) for ev in events)}


def timeline(e: dict) -> dict:
    """Series for the charts per level, as offsets (s) from the level's start: telemetry samples, and per bucket
    from the events: completions (per minute and per second), queries started per second, p95 wall and queued
    time, data read (input, from the cache, from storage) and CPU per second, and queued time per resource group.
    The same level of two runs ran the same work, so their lines can be laid over each other."""
    out = {}
    for lv in e["levels"]:
        t0, t1 = lv["start"], lv["end"]
        prev: dict | None = None
        tel = []
        for s in e["telemetry"]:
            if not t0 - 5 <= s.get("ts", 0) <= t1 + 5:
                continue
            p = {"t": round(s["ts"] - t0, 1), "running": s.get("running"), "queued": s.get("queued"),
                 "blocked": s.get("blocked"), "cpu": s.get("cpu_load"), "cpu_max": s.get("cpu_load_max"),
                 "heap": s.get("heap_used_max_frac"), "pool": s.get("pool_reserved_max_frac"),
                 "memory": s.get("cluster_total_memory_bytes"), "splits": s.get("running_splits")}
            if prev is not None:   # the cache's hit ratio between two samples (JMX counters)
                cached = _delta(s, prev, "cache_read_bytes_total")
                ext = _delta(s, prev, "external_read_bytes_total")
                p["cache_hit"] = telemetry.cache_hit_ratio(cached, ext)
                dt = s["ts"] - prev["ts"]
                if dt > 0 and cached is not None and ext is not None:
                    p["cache_read_bps"], p["external_read_bps"] = round(cached / dt), round(ext / dt)
            prev = s
            tel.append({k: v for k, v in p.items() if v is not None})
        size = max(1, min(60, round((t1 - t0) / 30)))   # about 30 buckets per level
        has = _reported([ev for ev in e["events"] if ev.get("level") == lv["name"]], _SUMS)
        buckets: dict[int, dict] = {}
        groups: dict[str, dict[int, list[float]]] = {}
        for ev in e["events"]:
            if ev.get("level") != lv["name"] or ev.get("status") == "not_started":
                continue
            sb = buckets.setdefault(int((ev["start"] - t0) // size), _bucket())
            sb["started"] += 1
            if isinstance(ev.get("queued_ms"), (int, float)):
                sb["queued"].append(ev["queued_ms"])
                if ev.get("resource_group"):
                    groups.setdefault(ev["resource_group"], {}).setdefault(int((ev["start"] - t0) // size), []).append(
                        ev["queued_ms"])
            if "end" not in ev:
                continue
            b = buckets.setdefault(int((ev["end"] - t0) // size), _bucket())
            b["finished"] += 1
            if ev.get("status") == "ok":
                b["walls"].append(ev.get("wall_ms") or 0)
            else:
                b["failed"] += 1
            for k in _SUMS:
                if isinstance(ev.get(k), (int, float)):
                    b[k] += ev[k]
            b["cached"] |= isinstance(ev.get("cache_bytes"), (int, float))
        lat = []
        for k, b in sorted(buckets.items()):
            if k < 0:
                continue
            row = {"t": k * size, "done": len(b["walls"]) * 60 / size, "p95": _round(stats.percentile(sorted(b["walls"]), 95)),
                   "qps": round(b["finished"] / size, 3), "started_qps": round(b["started"] / size, 3),
                   "failed": b["failed"], "queued_p95": _round(stats.percentile(sorted(b["queued"]), 95)),
                   "input_bps": round(b["input_bytes"] / size) if "input_bytes" in has else None,
                   "cache_bps": round(b["cache_bytes"] / size) if "cache_bytes" in has else None,
                   "storage_bps": round(b["storage_bytes"] / size) if "storage_bytes" in has else None,
                   "cpu_cores": round(b["cpu_ms"] / 1000 / size, 3) if "cpu_ms" in has else None,
                   "cache_hit": telemetry.cache_hit_ratio(b["cache_bytes"] if b["cached"] else None, b["storage_bytes"])}
            lat.append({k2: v for k2, v in row.items() if v is not None})
        orig = _original_series(e, lv, size)
        waits = {g: [{"t": k * size, "queued_p95": _round(stats.percentile(sorted(v), 95)), "n": len(v)}
                     for k, v in sorted(bs.items()) if k >= 0]
                 for g, bs in groups.items()}
        out[lv["name"]] = {"telemetry": tel, "latency": lat, "groups": _group_series(e, t0, t1), "group_waits": waits,
                           "bucket_s": size, **({"original": orig} if orig else {})}
    return {"label": e["label"], "levels": out}


def _original_series(e: dict, lv: dict, size: int) -> list[dict]:
    """A replay's window as it originally ran, on the replay's time axis: every query starts at its scheduled time
    (the original arrival, scaled by the speed) and takes its original wall time from the audit table, bucketed as
    the replay's own latency series is. Empty for load tests and events without the original's numbers."""
    t0 = lv["start"]
    has = _reported([ev for ev in e["events"] if ev.get("level") == lv["name"]], _SUMS, "orig_")
    buckets: dict[int, dict] = {}
    for ev in e["events"]:
        if ev.get("level") != lv["name"] or not isinstance(ev.get("sched"), (int, float)):
            continue
        ow = ev.get("orig_wall_ms")
        if not isinstance(ow, (int, float)):
            continue
        sb = buckets.setdefault(int((ev["sched"] - t0) // size), _bucket())
        sb["started"] += 1
        if isinstance(ev.get("orig_queued_ms"), (int, float)):
            sb["queued"].append(ev["orig_queued_ms"])
        b = buckets.setdefault(int((ev["sched"] + ow / 1000 - t0) // size), _bucket())
        b["finished"] += 1
        if str(ev.get("orig_state") or "").upper() == "FINISHED":
            b["walls"].append(ow)
        else:
            b["failed"] += 1
        for k in _SUMS:
            if isinstance(ev.get(f"orig_{k}"), (int, float)):
                b[k] += ev[f"orig_{k}"]
    out = []
    for k, b in sorted(buckets.items()):
        if k < 0:
            continue
        row = {"t": k * size, "done": len(b["walls"]) * 60 / size, "p95": _round(stats.percentile(sorted(b["walls"]), 95)),
               "qps": round(b["finished"] / size, 3), "started_qps": round(b["started"] / size, 3),
               "failed": b["failed"], "queued_p95": _round(stats.percentile(sorted(b["queued"]), 95)),
               "input_bps": round(b["input_bytes"] / size) if "input_bytes" in has else None,
               "cpu_cores": round(b["cpu_ms"] / 1000 / size, 3) if "cpu_ms" in has else None}
        out.append({k2: v for k2, v in row.items() if v is not None})
    return out


_SUMS = ("input_bytes", "cache_bytes", "storage_bytes", "cpu_ms")


def _bucket() -> dict:
    return {"started": 0, "finished": 0, "failed": 0, "walls": [], "queued": [], "input_bytes": 0.0,
            "cache_bytes": 0.0, "storage_bytes": 0.0, "cpu_ms": 0.0, "cached": False}   # cached: any event reports a cache


def _delta(s: dict, prev: dict, key: str) -> float | None:
    a, b = s.get(key), prev.get(key)
    return a - b if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None


DRILL_TOP = 15
_DRILL_FIELDS = ("key", "group", "user", "source", "resource_group", "status", "error_name", "wall_ms", "queued_ms",
                 "cpu_ms", "input_bytes", "cache_bytes", "storage_bytes", "peak_mem", "rows", "orig_wall_ms",
                 "orig_queued_ms", "orig_resource_group", "query_ids")


def drilldown(e: dict, lv: dict) -> dict:
    """The queries of one level to look into: the slowest, the longest queued, the ones that read the most, the
    failures, the ones that got much slower than originally (replay), and every query broken down by user, source,
    resource group and status. Small enough for load.json and the MCP server; every event is in events.csv."""
    evs = [ev for ev in e["events"] if ev.get("level") == lv["name"]]
    has = _reported(evs, (*_SUMS, "queued_ms"))
    t0 = lv["start"]

    def brief(ev: dict) -> dict:
        row = {k: ev[k] for k in _DRILL_FIELDS if ev.get(k) is not None}
        row["t"] = round(ev["start"] - t0, 1)
        if isinstance(ev.get("orig_wall_ms"), (int, float)) and ev["orig_wall_ms"] > 0 and ev.get("status") == "ok":
            row["wall_ratio"] = round(ev["wall_ms"] / ev["orig_wall_ms"], 2)
        return row

    def top(pool: list[dict], key) -> list[dict]:
        return [brief(ev) for ev in sorted(pool, key=key, reverse=True)[:DRILL_TOP]]

    ok = [ev for ev in evs if ev.get("status") == "ok"]
    num = lambda k: (lambda ev: ev.get(k) or 0)
    slower = [ev for ev in ok if isinstance(ev.get("orig_wall_ms"), (int, float)) and ev["orig_wall_ms"] > 100]

    def breakdown(field: str) -> list[dict]:
        rows: dict[str, dict] = {}
        for ev in evs:
            name = str(ev.get(field) or "–")
            r = rows.setdefault(name, {"name": name, "queries": 0, "failed": 0, "walls": [], "queued": [],
                                       "cpu_ms": 0.0, "input_bytes": 0.0, "cache_bytes": 0.0, "storage_bytes": 0.0,
                                       "cached": False})
            r["queries"] += 1
            if ev.get("status") != "ok":
                r["failed"] += 1
            else:
                r["walls"].append(ev.get("wall_ms") or 0)
            if isinstance(ev.get("queued_ms"), (int, float)):
                r["queued"].append(ev["queued_ms"])
            for k in _SUMS:
                r[k] += ev.get(k) or 0
            r["cached"] |= ev.get("cache_bytes") is not None
        out = []
        cost = (lambda r: r["cpu_ms"]) if "cpu_ms" in has else (lambda r: sum(r["walls"]))
        for r in sorted(rows.values(), key=lambda r: (-cost(r), -r["queries"]))[:20]:
            w, q = sorted(r.pop("walls")), sorted(r.pop("queued"))
            r.update({"wall_p50_ms": stats.percentile(w, 50), "wall_p95_ms": stats.percentile(w, 95),
                      "queued_p95_ms": stats.percentile(q, 95),
                      "cache_hit_ratio": telemetry.cache_hit_ratio(r["cache_bytes"] if r.pop("cached") else None,
                                                                   r["storage_bytes"])})
            out.append({k: (round(v, 1) if isinstance(v, float) else v) for k, v in r.items()
                        if v is not None and (k in has or k not in _SUMS)})
        return out

    return {"slowest": top(ok, num("wall_ms")),
            "longest_queued": top(evs, num("queued_ms")) if "queued_ms" in has else [],
            "most_input": top(ok, num("input_bytes")) if "input_bytes" in has else [],
            "most_cpu": top(ok, num("cpu_ms")) if "cpu_ms" in has else [],
            "failed": [brief(ev) for ev in evs if ev.get("status") not in ("ok", "not_started")][:DRILL_TOP],
            "slower_than_original": top(slower, lambda ev: ev["wall_ms"] / ev["orig_wall_ms"]) if slower else [],
            "by_user": breakdown("user"), "by_source": breakdown("source"),
            "by_resource_group": breakdown("resource_group"), "by_status": breakdown("status"),
            "by_sql_group": breakdown("group")}


# What each user (source, resource group, SQL group) went through, so that runs with other settings can be put side
# by side: the percentiles of the time a query took, waited in the queue and ran, its CPU and memory, and how that
# moved over the level. A replay also gets the same for the window as it originally ran (from the audit table).
EXP_DIMS = (("user", "user"), ("source", "source"), ("resource_group", "resource_group"), ("sql_group", "group"))
EXP_ROWS = 25          # rows per dimension (the ones with the most queries)
EXP_SERIES = 8         # names per dimension with a series over time
EXP_PERCENTILES = (1, 5, 10, 20, 30, 40, 50, 60, 70, 75, 80, 85, 90, 95, 97, 98, 99)


def _exp_measures(ev: dict, orig: bool) -> dict:
    """The numbers of one query: wall, queued, running (wall minus queued), CPU, peak memory, input; from the
    replay's own execution or, with `orig`, from its original execution in the audit table."""
    pre = "orig_" if orig else ""
    if orig:
        ok = str(ev.get("orig_state") or "").upper() == "FINISHED" and not ev.get("orig_error_name")
    else:
        ok = ev.get("status") == "ok"
    out: dict = {"ok": ok}
    for k in ("wall_ms", "queued_ms", "cpu_ms", "peak_mem", "input_bytes"):
        v = ev.get(pre + k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = float(v)
    if "wall_ms" in out:
        out["run_ms"] = max(0.0, out["wall_ms"] - out.get("queued_ms", 0.0))
    return out


def _pcts(vals: list[float], ps: tuple = (50, 90, 95, 99)) -> dict | None:
    if not vals:
        return None
    vals = sorted(vals)
    out = {f"p{p}": _round(stats.percentile(vals, p)) for p in ps}
    out["mean"] = _round(sum(vals) / len(vals))
    out["max"] = _round(vals[-1])
    return out


def _exp_rows(items: list[tuple[str, dict, dict]], total_cpu: float, ratios: bool, has: set[str]) -> list[dict]:
    """items: (name, measures, event); `has`: the numbers that the level reports (_reported); `ratios`: also each
    query's wall time against its original (replays)."""
    rows: dict[str, dict] = {}
    for name, m, ev in items:
        r = rows.setdefault(name, {"name": name, "queries": 0, "failed": 0, "wall": [], "queued": [], "run": [],
                                   "cpu": [], "mem": [], "input_bytes": 0.0, "cpu_ms": 0.0, "queued_sum": 0.0,
                                   "wall_sum": 0.0, "ratios": []})
        r["queries"] += 1
        if not m["ok"]:
            r["failed"] += 1
        if "queued_ms" in m:
            r["queued"].append(m["queued_ms"])
            r["queued_sum"] += m["queued_ms"]
        r["cpu_ms"] += m.get("cpu_ms", 0.0)
        r["input_bytes"] += m.get("input_bytes", 0.0)
        if m["ok"] and "wall_ms" in m:
            r["wall"].append(m["wall_ms"])
            r["run"].append(m["run_ms"])
            r["wall_sum"] += m["wall_ms"]
            if "cpu_ms" in m:
                r["cpu"].append(m["cpu_ms"])
            if "peak_mem" in m:
                r["mem"].append(m["peak_mem"])
            ow = ev.get("orig_wall_ms")
            if ratios and isinstance(ow, (int, float)) and ow > 100:
                r["ratios"].append(m["wall_ms"] / ow)
    out = []
    for r in sorted(rows.values(), key=lambda r: (-r["queries"], r["name"]))[:EXP_ROWS]:
        row = {"name": r["name"], "queries": r["queries"], "failed": r["failed"],
               "wall_ms": _pcts(r["wall"]), "queued_ms": _pcts(r["queued"]), "run_ms": _pcts(r["run"]),
               "cpu_ms": _pcts(r["cpu"], (50, 95)), "peak_mem": _pcts(r["mem"], (50, 95)),
               "cpu_ms_total": _round(r["cpu_ms"]) if "cpu_ms" in has else None,
               "input_bytes_total": round(r["input_bytes"]) if "input_bytes" in has else None,
               "cpu_share": round(r["cpu_ms"] / total_cpu, 4) if total_cpu else None,
               # of the time this user's queries took, the part they spent waiting in the queue
               "queued_share": round(r["queued_sum"] / r["wall_sum"], 4) if r["queued"] and r["wall_sum"] else None,
               "slowdown_vs_original": _pcts(r["ratios"], (50, 95)) if r["ratios"] else None}
        out.append({k: v for k, v in row.items() if v is not None})
    return out


def _exp_point(t: float, ms: list[dict]) -> dict:
    walls = sorted(x["wall_ms"] for x in ms if x["ok"] and "wall_ms" in x)
    queued = sorted(x["queued_ms"] for x in ms if "queued_ms" in x)
    row = {"t": t, "n": len(ms), "p50": _round(stats.percentile(walls, 50)), "p95": _round(stats.percentile(walls, 95)),
           "queued_p95": _round(stats.percentile(queued, 95))}
    return {k: v for k, v in row.items() if v is not None}


def experience(e: dict, lv: dict, orig: bool = False) -> dict | None:
    """Per user, source, resource group and SQL group of one level: queries, failures, the p50 / p90 / p95 / p99
    of wall, queued and running time (wall minus queued), CPU and peak memory per query, the share of all CPU and
    of the time spent queued; the latency distribution (EXP_PERCENTILES); and per bucket of the level, for the
    names with the most queries, the p50 / p95 wall and p95 queued time of the queries that arrived then (a replay
    buckets by the scheduled arrival, so the runs of one window line up). `orig`: the window as it originally ran,
    from the audit table (replays only; None when the events lack the original numbers)."""
    evs = [ev for ev in e["events"] if ev.get("level") == lv["name"] and ev.get("status") != "not_started"]
    if orig:
        evs = [ev for ev in evs if "orig_state" in ev and isinstance(ev.get("orig_wall_ms"), (int, float))]
    if not evs:
        return None
    t0 = lv["start"]
    size = max(1, min(60, round((lv["end"] - t0) / 30)))
    measured = [(ev, _exp_measures(ev, orig)) for ev in evs]
    total_cpu = sum(m.get("cpu_ms", 0.0) for _, m in measured)
    has = _reported([m for _, m in measured], ("cpu_ms", "input_bytes"))
    dims, series = {}, {}
    for dim, field in EXP_DIMS:
        key = ("orig_resource_group" if orig and dim == "resource_group" else field)
        items = [(str(ev.get(key) or "–"), m, ev) for ev, m in measured]
        rows = _exp_rows(items, total_cpu, ratios=not orig, has=has)
        dims[dim] = rows
        top = [r["name"] for r in rows[:EXP_SERIES]]
        per: dict[str, dict[int, list[dict]]] = {n: {} for n in top}
        for name, m, ev in items:
            if name not in per:
                continue
            at = ev.get("sched") if isinstance(ev.get("sched"), (int, float)) else ev.get("start")
            if not isinstance(at, (int, float)) or at < t0:
                continue
            per[name].setdefault(int((at - t0) // size), []).append(m)
        series[dim] = {n: [_exp_point(b * size, ms) for b, ms in sorted(bs.items())] for n, bs in per.items()}
    dist = {}
    for k in ("wall_ms", "queued_ms", "run_ms"):
        vals = sorted(m[k] for _, m in measured if m["ok"] and k in m)
        if vals:
            dist[k] = [[p, _round(stats.percentile(vals, p))] for p in EXP_PERCENTILES]
    return {"by": dims, "over_time": series, "bucket_s": size, "distribution": dist}


def _group_series(e: dict, t0: float, t1: float) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in e["telemetry"]:
        if t0 - 5 <= s.get("ts", 0) <= t1 + 5:
            for g, (running, queued) in (s.get("groups") or {}).items():
                out.setdefault(g, []).append({"t": round(s["ts"] - t0, 1), "running": running, "queued": queued})
    return out


def _downsample(points: list[dict], n: int = 300) -> list[dict]:
    step = max(1, len(points) // n)
    return points[::step]


def analysis(results: list[dict]) -> dict:
    """Everything the report shows, as JSON for agents and the site (`load.json`): per run and configuration
    the levels with their summaries, resource groups, comparison with the original executions, SQL groups,
    the cluster profile (also flattened, for diffs) and downsampled timelines. Raw events are in events.csv."""
    es = entries(results)
    r0 = results[0]
    is_replay = (r0.get("run_config") or {}).get("kind") == "replay"
    max_fail = None if is_replay else _max_failure_share(results)
    out_entries = []
    for e in es:
        tl = timeline(e)["levels"]
        out_entries.append({
            "label": e["label"], "run_id": e["run_id"], "config_id": e["config_id"], "version": e.get("version"),
            "engine": e["engine"], **({"client": e["client"]} if e["client"] else {}),
            "labels": e["labels"], "attributes": e.get("attributes") or {}, "notes": e.get("notes"),
            "started_at": e["started_at"],
            "replay_window": ({"from": (e.get("source") or {}).get("from"), "to": (e.get("source") or {}).get("to")}
                              if e.get("source") else None),
            "levels": [{**lv, "summary": next((s for s in e["summary"] if s["level"] == lv["name"]), None),
                        "verdict": verdict(next((s for s in e["summary"] if s["level"] == lv["name"]), {}) or {},
                                           (e.get("compare") or {}).get(lv["name"]), max_failure_share=max_fail),
                        "resource_groups": resource_groups(e, lv),
                        "compare": (e.get("compare") or {}).get(lv["name"]),
                        "timeline": {"telemetry": _downsample(tl[lv["name"]]["telemetry"]),
                                     "latency": tl[lv["name"]]["latency"], "bucket_s": tl[lv["name"]]["bucket_s"],
                                     "groups": {g: _downsample(v) for g, v in tl[lv["name"]]["groups"].items()},
                                     "group_waits": tl[lv["name"]]["group_waits"],
                                     **({"original": tl[lv["name"]]["original"]} if "original" in tl[lv["name"]] else {})},
                        "queries": drilldown(e, lv),
                        "experience": experience(e, lv),
                        **({"experience_original": x} if (x := experience(e, lv, orig=True)) else {})}
                       for lv in e["levels"]],
            "resource_group_limits": group_limits(e),
            "sql_groups": e["groups"][:50],
            "skipped": e.get("skipped"), "warmup_errors": e.get("warmup_errors"),
            "cluster_profile": e.get("profile"), "cluster_profile_flat": clusterprofile.flatten(e.get("profile")),
            "effective_config": (e.get("config") or {}).get("effective_config"),
        })
    templates = {}
    for e in es:
        templates.update(e["templates"])
    return {"schema": "ldbench-load/1", "kind": (r0.get("run_config") or {}).get("kind"),
            "workload_id": r0.get("workload_id"), "runs": [r["run_id"] for r in results],
            "names": [r.get("name") for r in results], "benchmark": r0.get("benchmark"),
            **({"dataset": r0["dataset"]} if r0.get("dataset") else {}),
            **({"datasets": r0["datasets"]} if r0.get("datasets") else {}),
            "load": r0.get("load"),
            "replay": r0.get("replay"), "machine": r0.get("machine"), "entries": out_entries,
            **({"time_use": r0["time_use"]} if len(results) == 1 and r0.get("time_use") else {}),
            **({"dataset_diff": ds_diff} if (ds_diff := dataset_state_diff(results)) else {}),
            "profile_diff": profile_diff(es), "sql_templates": templates,
            "attributes_diff": attributes.diff({e["label"]: e.get("attributes") or {} for e in es}),
            "compare": compare_entries(out_entries, max_failure_share=max_fail) if len(out_entries) > 1 else None,
            # replays of one window: every run against the window as it originally ran
            "compare_original": _compare_original(out_entries),
            "files": {"events": "events.csv", "telemetry": "telemetry.csv", "resource_groups": "resource_groups.csv",
                      "sql_groups": "sql_groups.csv", "result": "result.json"}}


def _compare_original(es: list[dict]) -> dict | None:
    windows = {json.dumps(e.get("replay_window"), sort_keys=True) for e in es}
    orig = original_entry(es[0]) if es and len(windows) == 1 else None
    return compare_entries([orig, *es], max_failure_share=None) if orig else None


# What the comparison of runs looks at, per level: (name, path in the level, unit, which way is better).
# The MCP server (mcp/src/index.ts COMPARE_METRICS) and the site use the same list.
COMPARE_METRICS = [
    ("qps", "summary.qps", "1/s", "higher"),
    ("success_rate", "summary.success_rate", "ratio", "higher"),
    ("wall_p50_ms", "summary.wall_ms.p50", "ms", "lower"),
    ("wall_p95_ms", "summary.wall_ms.p95", "ms", "lower"),
    ("wall_p99_ms", "summary.wall_ms.p99", "ms", "lower"),
    ("queued_p50_ms", "summary.queued_ms.p50", "ms", "lower"),
    ("queued_p95_ms", "summary.queued_ms.p95", "ms", "lower"),
    ("lag_p95_ms", "summary.lag_ms.p95", "ms", "lower"),
    ("between_ms", "summary.between_ms", "ms", None),
    ("analysis_p95_ms", "summary.phases.analysis.p95", "ms", "lower"),
    ("planning_p95_ms", "summary.phases.planning.p95", "ms", "lower"),
    ("execution_p95_ms", "summary.phases.execution.p95", "ms", "lower"),
    ("resource_wait_p95_ms", "summary.phases.resource_wait.p95", "ms", "lower"),
    ("cpu_ms_total", "summary.cpu_ms_total", "ms", "lower"),
    ("engine_cpu_ms_total", "summary.engine_cpu_ms_total", "ms", "lower"),
    ("engine_cpu_ms_per_query", "summary.engine_cpu_ms_per_query", "ms", "lower"),
    ("input_bytes_total", "summary.input_bytes_total", "bytes", None),
    ("input_rows_total", "summary.input_rows_total", "rows", None),
    ("read_ms_total", "summary.read_ms_total", "ms", "lower"),
    ("net_bytes_total", "summary.net_bytes_total", "bytes", None),
    ("out_bytes_total", "summary.out_bytes_total", "bytes", None),
    ("cache_bytes_total", "summary.cache_bytes_total", "bytes", None),
    ("storage_bytes_total", "summary.storage_bytes_total", "bytes", "lower"),
    ("cache_hit_ratio", "summary.cache_hit_ratio", "ratio", "higher"),
    ("peak_running", "summary.cluster.peak_running", "queries", None),
    ("peak_queued", "summary.cluster.peak_queued", "queries", "lower"),
    ("mean_queued", "summary.cluster.mean_queued", "queries", "lower"),
    ("mean_cpu_load", "summary.cluster.mean_cpu_load", "ratio", None),
    ("peak_cpu_load", "summary.cluster.peak_cpu_load", "ratio", None),
    ("peak_heap_frac", "summary.cluster.peak_heap_frac", "ratio", "lower"),
    ("peak_pool_frac", "summary.cluster.peak_pool_frac", "ratio", "lower"),
    ("peak_cluster_memory_bytes", "summary.cluster.peak_cluster_memory_bytes", "bytes", "lower"),
    ("gc_ms", "summary.cluster.gc_ms", "ms", "lower"),
    ("spilled_bytes", "summary.cluster.spilled_bytes", "bytes", "lower"),
    ("cluster_cache_hit_ratio", "summary.cluster.cache_hit_ratio", "ratio", "higher"),
    ("killed_oom", "summary.cluster.killed_oom", "queries", "lower"),
    ("replay_wall_ratio_p50", "compare.wall_ratio.p50", "x", "lower"),
    ("replay_wall_ratio_p95", "compare.wall_ratio.p95", "x", "lower"),
    ("replay_newly_failed", "compare.newly_failed", "queries", "lower"),
]
GROUP_METRICS = [("queries", "queries", None), ("queued_p95_ms", "queued_ms.p95", "lower"),
                 ("wall_p95_ms", "wall_ms.p95", "lower"), ("peak_queued", "peak_queued", "lower"),
                 ("time_at_limit", "time_at_limit", None), ("rejected", "rejected", "lower"),
                 ("cpu_ms", "cpu_ms", "lower")]


# Per table, what the comparison looks at: (name, key in a table row, which way is better).
TABLE_METRICS = [("queries", "queries", None), ("bytes", "bytes", None), ("rows", "rows", None),
                 ("read_ms", "read_ms", "lower"), ("cache_hit_ratio", "cache_hit_ratio", "higher"),
                 ("storage_bytes", "storage_bytes", "lower"), ("wall_p95_ms", "wall_p95_ms", "lower")]
MAX_COMPARE_TABLES = 25


def original_entry(e: dict) -> dict | None:
    """A replay's window as it originally ran, shaped like an entry (levels with a summary) so that it can be
    compared with the replays: only what the audit table has (latency, queueing, CPU, data read, cache, tables)."""
    levels = [{"name": lv["name"], "speed": 1, "multiplier": 1, "window_from": lv.get("window_from"),
               "window_to": lv.get("window_to"), "summary": (lv.get("summary") or {}).get("original"),
               "resource_groups": []}
              for lv in e.get("levels") or [] if (lv.get("summary") or {}).get("original")]
    if not levels:
        return None
    return {"label": "original", "run_id": e.get("run_id"), "config_id": "original", "original": True,
            "attributes": {}, "notes": "the window as it originally ran (from the audit table)",
            "replay_window": e.get("replay_window"), "levels": levels}


def compare_tables(base: list[dict] | None, other: list[dict] | None, change=None) -> list[dict]:
    """Per table of either side (largest baseline reads first): each TABLE_METRICS value with its change."""
    b = {t["table"]: t for t in base or []}
    o = {t["table"]: t for t in other or []}
    names = sorted(set(b) | set(o), key=lambda n: (-((b.get(n) or o.get(n) or {}).get("bytes") or 0), n))
    rows = []
    for name in names[:MAX_COMPARE_TABLES]:
        row = {"table": name}
        for metric, key, better in TABLE_METRICS:
            bv, ov = _get(b.get(name), key), _get(o.get(name), key)
            if bv is not None or ov is not None:
                row[metric] = {"baseline": bv, "value": ov, **(change or _change)(bv, ov, better)}
        rows.append(row)
    return rows


def _get(d: dict | None, path: str):
    for part in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d if isinstance(d, (int, float)) and not isinstance(d, bool) else None


def _change(base: float | None, other: float | None, better: str | None) -> dict:
    out: dict = {}
    if base is None or other is None:
        return out
    out["delta"] = round(other - base, 4)
    if base:
        out["change"] = round((other - base) / abs(base), 4)
    if better and other != base:
        out["better"] = (other > base) == (better == "higher")
    return out


def not_comparable(base: dict | None, other: dict | None,
                   max_failure_share: float | None = DEFAULT_MAX_FAILURE_SHARE) -> str | None:
    """Why the numbers of a level say nothing about the engines: the summaries of a level in two runs."""
    why: list[str] = []
    for s in (base, other):
        if not s:
            continue
        if s.get("disturbed"):
            why.append(s["disturbed"])
        if fail_why := failure_incomparable(s, max_failure_share):
            why.append(fail_why)
    return "; ".join(dict.fromkeys(why)) or None


def between_note(engines: list[tuple[str, str | None, dict | None]]) -> str | None:
    """What makes queries per second of different engines different besides the engines: how long their users wait
    between two queries. `engines`: (label, engine, summary of the level)."""
    known = [(label, s["between_ms"]) for label, _, s in engines if s and s.get("between_ms") is not None]
    if len({engine or "trino" for _, engine, _ in engines}) < 2 or not known:
        return None
    return ("different engines: queries per second include what a user waits between two queries ("
            + ", ".join(f"{label} {ms:g} ms" for label, ms in known) + "), wall times do not")


def compare_entries(es: list[dict], min_change: float = 0.1,
                    max_failure_share: float | None = DEFAULT_MAX_FAILURE_SHARE) -> dict:
    """Every run (and configuration) against the first, level by level: each metric of COMPARE_METRICS with the
    values, the change and whether it is better; every resource group; the attributes and profile fields that
    differ; and the highlights (changes of at least `min_change`, largest first) that tell what happened. A level that
    a restart of the engine, a query that did not stop, or too many refusals/failures disturbed says `not_comparable`
    and has values only."""
    base = es[0]
    out = {"baseline": base["label"], "others": []}
    for e in es[1:]:
        levels, highlights = [], []
        for lv in e["levels"]:
            b = next((x for x in base["levels"] if x["name"] == lv["name"]), None)
            if b is None:
                continue
            metrics = {}
            why = not_comparable(b.get("summary"), lv.get("summary"), max_failure_share=max_failure_share)
            change = (lambda *_: {}) if why else _change
            for name, path, unit, better in COMPARE_METRICS:
                bv, ov = _get(b, path), _get(lv, path)
                if bv is None and ov is None:
                    continue
                metrics[name] = {"baseline": bv, "value": ov, "unit": unit, **change(bv, ov, better)}
                c = metrics[name].get("change")
                if c is not None and abs(c) >= min_change and better:
                    highlights.append({"level": lv["name"], "metric": name, "baseline": bv, "value": ov, "unit": unit,
                                       "change": c, "better": metrics[name].get("better")})
            groups = []
            bg = {g["group"]: g for g in b.get("resource_groups") or []}
            for g in lv.get("resource_groups") or []:
                ref = bg.get(g["group"])
                row = {"group": g["group"]}
                for name, path, better in GROUP_METRICS:
                    bv, ov = _get(ref, path), _get(g, path)
                    if bv is not None or ov is not None:
                        row[name] = {"baseline": bv, "value": ov, **change(bv, ov, better)}
                groups.append(row)
            note = between_note([(x["label"], x.get("engine"), y.get("summary")) for x, y in ((base, b), (e, lv))])
            levels.append({"level": lv["name"], **({"not_comparable": why} if why else {}),
                           **({"note": note} if note else {}), "metrics": metrics, "resource_groups": groups,
                           "tables": compare_tables((b.get("summary") or {}).get("tables"),
                                                    (lv.get("summary") or {}).get("tables"), change)})
        highlights.sort(key=lambda h: -abs(h["change"]))
        out["others"].append({"label": e["label"], "run_id": e["run_id"], "config_id": e["config_id"],
                              "attributes": e.get("attributes") or {}, "levels": levels,
                              "highlights": highlights[:20]})
    return out


def _csv(path: Path, rows: list[dict], first: tuple[str, ...] = ()) -> None:
    import csv

    keys = list(dict.fromkeys([*first, *(k for r in rows for k in r)]))
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})


def export(result_paths: list[Path], out: Path, max_events: int | None = None) -> list[Path]:
    """load.json plus CSV files (events, telemetry, resource groups, SQL groups, tables) of one or more runs, for agents,
    notebooks and spreadsheets."""
    results = [read_json(Path(p)) for p in result_paths]
    out.mkdir(parents=True, exist_ok=True)
    a = analysis(results)
    (out / "load.json").write_text(json.dumps(a, separators=(",", ":"), default=str))
    events, tel, rgs, groups, tables = [], [], [], [], []
    for e in entries(results):
        base = {"run_id": e["run_id"], "config_id": e["config_id"], "label": e["label"]}
        events += [{**base, **ev} for ev in e["events"]]
        for s in e["telemetry"]:
            row = {**base, **{k: v for k, v in s.items() if k not in ("groups", "states", "group_limits")}}
            for g, (running, queued) in (s.get("groups") or {}).items():
                row[f"group:{g}:running"], row[f"group:{g}:queued"] = running, queued
            for st, n in (s.get("states") or {}).items():
                row[f"state:{st}"] = n
            tel.append(row)
        for lv in e["levels"]:
            for g in resource_groups(e, lv):
                q, w = g.get("queued_ms") or {}, g.get("wall_ms") or {}
                rgs.append({**base, "level": lv["name"], **{k: v for k, v in g.items() if k not in ("queued_ms", "wall_ms")},
                            "queued_p50_ms": q.get("p50"), "queued_p95_ms": q.get("p95"),
                            "wall_p50_ms": w.get("p50"), "wall_p95_ms": w.get("p95")})
            summ = next((x for x in e["summary"] if x.get("level") == lv["name"]), None) or {}
            for source, rows in (("run", summ.get("tables")), ("original", (summ.get("original") or {}).get("tables"))):
                tables += [{**base, "level": lv["name"], "source": source, **t} for t in rows or []]
        groups += [{**base, **g} for g in e["groups"]]
    if max_events is not None:
        events = events[:max_events]
    files = [out / "load.json"]
    for name, rows, first in (("events.csv", events, ("run_id", "config_id", "level", "key", "group", "user", "status")),
                              ("telemetry.csv", tel, ("run_id", "config_id", "ts")),
                              ("resource_groups.csv", rgs, ("run_id", "config_id", "level", "group")),
                              ("sql_groups.csv", groups, ("run_id", "config_id", "group")),
                              ("tables.csv", tables, ("run_id", "config_id", "level", "source", "table"))):
        _csv(out / name, rows, first)
        files.append(out / name)
    return files


def _flatten_groups(groups: list | None, prefix: str = "") -> dict[str, dict]:
    """Trino's file-based resource group JSON (rootGroups / subGroups) as {path: limits}."""
    out: dict[str, dict] = {}
    for g in groups or []:
        if not isinstance(g, dict) or "name" not in g:
            continue
        path = f"{prefix}.{g['name']}" if prefix else str(g["name"])
        out[path] = {k: g[k] for k in ("hardConcurrencyLimit", "softConcurrencyLimit", "maxQueued", "softMemoryLimit",
                                       "schedulingPolicy", "schedulingWeight", "softCpuLimit", "hardCpuLimit")
                     if k in g}
        out.update(_flatten_groups(g.get("subGroups"), path))
    return out


def group_limits(e: dict) -> dict[str, dict]:
    """Configured limits per resource group: what ldbench applied (variant `resource_groups`), what the user
    provided (--resource-groups-file) and what the cluster exported to JMX (groups with jmxExport)."""
    out: dict[str, dict] = {}
    applied = ((e.get("config") or {}).get("overrides") or {}).get("resource_groups") or {}
    provided = (((e.get("profile") or {}).get("provided") or {}).get("resource_groups") or {}).get("parsed") or {}
    for cfg in (provided, applied):
        for path, lim in _flatten_groups(cfg.get("rootGroups") if isinstance(cfg, dict) else None).items():
            out.setdefault(path, {}).update(lim)
    names = {"hardconcurrencylimit": "hardConcurrencyLimit", "softconcurrencylimit": "softConcurrencyLimit",
             "maxqueuedqueries": "maxQueued", "softmemorylimitbytes": "softMemoryLimitBytes",
             "schedulingpolicy": "schedulingPolicy", "schedulingweight": "schedulingWeight"}
    for path, lim in (((e.get("profile") or {}).get("discovered") or {}).get("resource_groups") or {}).items():
        cur = out.setdefault(path, {})
        for k, v in lim.items():
            if k in names:
                cur.setdefault(names[k], v)
    for s in e.get("telemetry") or []:   # groups Trino created during the run, read by the sampler
        for path, lim in (s.get("group_limits") or {}).items():
            cur = out.setdefault(path, {})
            for k, v in lim.items():
                cur.setdefault(k, v)
    return out


def _fmt_limits(lim: dict | None) -> str:
    if not lim:
        return "–"
    parts = []
    if "hardConcurrencyLimit" in lim:
        parts.append(f"run ≤{lim['hardConcurrencyLimit']}")
    if "maxQueued" in lim:
        parts.append(f"queue ≤{lim['maxQueued']}")
    mem = lim.get("softMemoryLimit") or (fmt_bytes(lim["softMemoryLimitBytes"]) if lim.get("softMemoryLimitBytes")
                                         else None)
    if mem:
        parts.append(f"mem {mem}")
    if lim.get("schedulingPolicy"):
        parts.append(str(lim["schedulingPolicy"]).lower())
    if lim.get("schedulingWeight") not in (None, 1):
        parts.append(f"weight {lim['schedulingWeight']}")
    return ", ".join(parts)


def resource_groups(e: dict, level: dict) -> list[dict]:
    """How every resource group behaved in one level: running and queued over time (telemetry: peak, mean, share of
    the time at its concurrency limit and with a queue) and its queries (events: count, rejected, queued and wall
    time percentiles, CPU), with the configured limits. Replay adds how many queries landed in another group than
    originally."""
    t0, t1 = level.get("measure_start", level["start"]), level["end"]
    samples = [s for s in e["telemetry"] if t0 <= s.get("ts", 0) <= t1 and s.get("groups")]
    limits = group_limits(e)
    names = {g for s in samples for g in s["groups"]}
    evs = [ev for ev in e["events"] if ev.get("level") == level["name"] and ev["start"] >= t0]
    has = _reported(evs, ("cpu_ms",))
    names |= {ev["resource_group"] for ev in evs if ev.get("resource_group")}
    rows = []
    for g in sorted(names):
        running = [s["groups"][g][0] for s in samples if g in s["groups"]]
        queued = [s["groups"][g][1] for s in samples if g in s["groups"]]
        lim = limits.get(g) or {}
        hard = lim.get("hardConcurrencyLimit")
        gev = [ev for ev in evs if ev.get("resource_group") == g]
        ok = [ev for ev in gev if ev.get("status") == "ok"]
        cpu_vals = [ev["cpu_ms"] for ev in ok if isinstance(ev.get("cpu_ms"), (int, float))]
        row = {"group": g, "limits": lim, "samples": len(running),
               "peak_running": max(running, default=None), "mean_running": stats.mean_or_none(running),
               "peak_queued": max(queued, default=None), "mean_queued": stats.mean_or_none(queued),
               "time_with_queue": round(sum(1 for q in queued if q > 0) / len(queued), 4) if queued else None,
               "time_at_limit": (round(sum(1 for r in running if r >= hard) / len(running), 4)
                                 if running and isinstance(hard, (int, float)) else None),
               "queries": len(gev), "ok": len(ok),
               "rejected": sum(1 for ev in gev if ev.get("status") == "rejected"),
               "queued_ms": stats.latency([ev["queued_ms"] for ev in ok if isinstance(ev.get("queued_ms"), (int, float))]),
               "wall_ms": stats.latency([ev["wall_ms"] for ev in ok]),
               "cpu_ms": round(sum(cpu_vals), 1) if "cpu_ms" in has else None}
        if "cpu_ms" in has and 0 < len(cpu_vals) < len(gev):
            row["partial_totals"] = {"cpu_ms": {"covered": len(cpu_vals), "total": len(gev)}}
        moved = [ev for ev in gev if ev.get("orig_resource_group") and ev["orig_resource_group"] != g]
        if moved:
            row["from_other_group"] = len(moved)
        rows.append({k: v for k, v in row.items() if v is not None})
    return rows


def by_cpu(es: list[dict]) -> bool:
    """Whether the SQL groups of every entry are sorted by CPU (sqlgroups.aggregate)."""
    return all(sqlgroups.sorted_by_cpu(e["groups"]) for e in es if e["groups"])


def group_rows(es: list[dict]) -> list[dict]:
    if not es:
        return []
    sorted_groups = [e["groups"] if by_cpu(es) else sorted(e["groups"], key=lambda g: -g["wall_ms_total"]) for e in es]
    top = [g["group"] for g in sorted_groups[0][:MAX_GROUPS]]
    for groups in sorted_groups[1:]:
        for g in groups[:5]:
            if g["group"] not in top:
                top.append(g["group"])
    templates = {}
    for e in es:
        templates.update(e["templates"])
    rows = []
    for gid in top:
        cells = {e["label"]: next((g for g in e["groups"] if g["group"] == gid), None) for e in es}
        rows.append({"group": gid, "template": templates.get(gid), "cells": cells})
    return rows


def profile_diff(es: list[dict]) -> list[dict]:
    profiles = {e["label"]: e["profile"] for e in es if e.get("profile")}
    rows = clusterprofile.diff(profiles) if len(profiles) > 1 else []
    cfgs = [{**e["config"], "id": e["label"]} for e in es if e["config"]]
    rows += [r for r in config_diff(cfgs) if not r["key"].startswith("session / query_max_execution_time")] \
        if len(cfgs) > 1 else []
    return rows


def _md(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def left_out_notes(results: list[dict]) -> list[str]:
    """The queries that a load test left out, one line per configuration and reason."""
    rows: dict[tuple, list[str]] = {}
    for r in results:
        for x in (r.get("load") or {}).get("left_out") or []:
            queries = rows.setdefault((x["configuration"], x["reason"]), [])
            if x["query"] not in queries:
                queries.append(x["query"])
    if not rows:
        return []
    shared = any((c.get("engine") or "trino") != "trino" for r in results for c in r.get("configurations") or [])
    return ["Left out for every configuration, so that all of them do the same work:" if shared else
            "Left out of the load test:", "",
            *(f"- {', '.join(f'`{q}`' for q in qs)}: {_md(cid)} cannot run "
              f"{'it' if len(qs) == 1 else 'them'}: {_md(why)}"
              for (cid, why), qs in rows.items()), ""]


def _cpu_meter_line(cm: dict | None) -> str | None:
    if not cm or not cm.get("measured"):
        return None
    targets = cm.get("targets") or []
    counted = ", ".join(f"{x['name']} ({x['role']})" for x in targets)
    idle = f", idle {cm['idle_cpu_ms_per_s']:.1f} ms/s (not subtracted)" if cm.get("idle_cpu_ms_per_s") is not None else ""
    return f"Engine CPU counted: {counted or 'engine cgroup'}{idle}"


def _dataset_map(r: dict) -> dict[str, dict] | None:
    """Layout -> dataset summary dict of a run, or None when not reported (older load results)."""
    dss = r.get("datasets")
    if isinstance(dss, dict) and dss:
        return {k: v for k, v in dss.items() if isinstance(v, dict)}
    ds = r.get("dataset")
    if isinstance(ds, dict) and ds:
        lay = (ds.get("layout") or {}).get("name") or (r.get("benchmark") or {}).get("layout") or "default"
        return {lay: ds}
    return None


def dataset_state_diff(results: list[dict]) -> str | None:
    """Clear note when compared load runs read different table states (Iceberg snapshots or dataset ids)."""
    if len(results) < 2:
        return None
    maps = [(r.get("run_id") or f"run-{i + 1}", _dataset_map(r)) for i, r in enumerate(results)]
    present = [(rid, m) for rid, m in maps if m is not None]
    if not present:
        return None
    missing = [rid for rid, m in maps if m is None]
    if missing:
        return ("table state is not reported for "
                + ", ".join(f"`{rid}`" for rid in missing)
                + "; cannot confirm the runs read the same Iceberg snapshots")
    layouts = sorted({lay for _, m in present for lay in m})
    diffs: list[str] = []
    for lay in layouts:
        ds_ids = {rid: (m.get(lay) or {}).get("id") for rid, m in present}
        tables = sorted({t for _, m in present for t in ((m.get(lay) or {}).get("tables") or {})})
        table_diffs: list[str] = []
        for t in tables:
            snaps = {rid: ((m.get(lay) or {}).get("tables") or {}).get(t, {}).get("snapshot_id")
                     for rid, m in present}
            if len({str(v) for v in snaps.values()}) > 1:
                parts = ", ".join(f"`{rid}`={v if v is not None else 'none'}" for rid, v in snaps.items())
                table_diffs.append(f"`{t}` ({parts})")
        if table_diffs:
            shown = ", ".join(table_diffs[:5])
            more = f" and {len(table_diffs) - 5} more" if len(table_diffs) > 5 else ""
            prefix = f"layout `{lay}`: " if len(layouts) > 1 else ""
            diffs.append(f"{prefix}{shown}{more}")
        elif len({str(v) for v in ds_ids.values()}) > 1:
            parts = ", ".join(f"`{rid}`={v or 'missing'}" for rid, v in ds_ids.items())
            diffs.append(f"layout `{lay}` ({parts})")
    if not diffs:
        return None
    return "runs read different table states: " + "; ".join(diffs)


def _load_fairness_warnings(results: list[dict], es: list[dict]) -> list[dict]:
    """Unequal limits (CPU, memory, servers, table data) plus unequal load settings across runs/configurations."""
    cfgs = [{**e["config"], "id": e["label"]} for e in es if e.get("config")]
    warnings = fairness_warnings(results[0], cfgs) if len(cfgs) >= 2 else []
    if len(results) >= 2:
        if ds_diff := dataset_state_diff(results):
            warnings.append({"dimension": "table state", "detail": ds_diff,
                             "values": {r["run_id"]: str(_dataset_map(r) or "not reported") for r in results}})
        by_run = {r["run_id"]: r.get("load") or {} for r in results}
        keys = ("users", "duration", "ramp", "think_time", "seed", "mix", "warmup", "distinct_users")
        diffs = []
        for k in keys:
            vals = {rid: ld.get(k) for rid, ld in by_run.items()}
            if len({json.dumps(v, sort_keys=True) for v in vals.values()}) > 1:
                diffs.append(f"{k} (" + ", ".join(f"`{rid}`={v}" for rid, v in vals.items()) + ")")
        if diffs:
            warnings.append({"dimension": "load settings", "detail": "; ".join(diffs),
                             "values": {rid: str(ld) for rid, ld in by_run.items()}})
    return warnings


def markdown(results: list[dict]) -> str:
    es = entries(results)
    r0 = results[0]
    kind = (r0.get("run_config") or {}).get("kind")
    max_fail = None if kind == "replay" else _max_failure_share(results)
    lines = [f"## ldbench {kind}: {' + '.join(r['name'] for r in results)}", ""]
    if kind == "load":
        b, ld = r0["benchmark"], r0.get("load") or {}
        rounds_n = (r0.get("settings") or {}).get("rounds", 1)
        rev = " (opposite order)" if (r0.get("settings") or {}).get("reverse_rounds") else ""
        rounds_txt = f", {rounds_n} round(s){rev}" if (rounds_n and rounds_n > 1) or rev else ""
        extra_parts = []
        if "distinct_users" in ld:
            du = ld["distinct_users"]
            if du == "per-user":
                extra_parts.append("one user name per virtual user")
            elif du == "one":
                extra_parts.append("single user name")
            else:
                extra_parts.append(f"{du} distinct user names")
        if ld.get("stop_early"):
            se_share = ld.get("stop_early_share", 0.9)
            extra_parts.append(f"stop early at ≥{se_share * 100:g}% refused/failed")
        extra_txt = (", " + ", ".join(extra_parts)) if extra_parts else ""
        lines.append(f"{b['title']} SF{b['scale_factor']}, layout `{b['layout']}`: users {ld.get('users')}, "
                     f"{ld.get('duration', 0):.0f} s per level after a {ld.get('ramp', 0):.0f} s ramp, "
                     f"think time {ld.get('think_time', 0):.0f} s, seed {ld.get('seed')}{rounds_txt}{extra_txt}.")
    else:
        rp = r0.get("replay") or {}
        lines.append(f"Replay of `{rp.get('table')}` from {rp.get('from')} to {rp.get('to')} "
                     f"({rp.get('selected', '?')} queries after filters), identity `{rp.get('identity')}`, "
                     f"source `{rp.get('source_from', 'audit')}`, client tags `{rp.get('client_tags_from', 'audit')}`.")
    lines += ["", f"Workload `{r0.get('workload_id')}`. Machine: {r0['machine'].get('display')}.", ""]
    if len(results) == 1 and len(r0.get("rounds") or []) > 1:
        order_parts = [f"Round {x['round'] + 1}: " + " → ".join(f"`{cid}`" for cid in x.get("order") or [])
                       for x in r0["rounds"]]
        lines += ["Round order: " + "; ".join(order_parts) + ".", ""]
    wids = {r.get("workload_id") for r in results}
    if len(wids) > 1:
        lines += ["> **Warning:** these runs have different workloads; levels are not comparable.", ""]
    lines += fairness_markdown(_load_fairness_warnings(results, es))
    lines += [line for r in results for line in command_cluster.notes(r)]
    for r in results:
        if used := timeuse.text(r):
            lines += [f"{_md(r['name'])}: {used}" if len(results) > 1 else used, ""]
    for cid, text in engine_notes([{**e["config"], "id": e["label"]} for e in es]):
        lines += [f"> **{_md(cid)}**: {_md(text)}", ""]
    lines += left_out_notes(results)
    for e in es:
        missing = (e.get("config") or {}).get("overrides_not_applied")
        meta = [f"{engine_label(e['engine'])} {e['version']}" if e.get("version") else None,
                {"in-process": "runs on the harness's machine (no network)",
                 "network": "runs on a server of its own (with the network)"}.get(e["client"]),
                f"labels: {', '.join(e['labels'])}" if e["labels"] else None,
                f"notes: {e['notes']}" if e.get("notes") else None,
                _cpu_meter_line((e.get("config") or {}).get("cpu_meter")),
                ("**settings the benchmark needs that this cluster does not get** (an existing cluster keeps its "
                 f"own): `{json.dumps(missing)}`") if missing else None]
        lines.append(f"- **{_md(e['label'])}**: " + "; ".join(m for m in meta if m) if any(meta) else
                     f"- **{_md(e['label'])}**")
    lines.append("")
    for row in level_rows(es):
        between = any(s and s.get("between_ms") is not None for s in row["cells"].values())   # not in older results
        has_failures = any(s and (failure_stats(s)[2] > 0 or failure_stats(s)[3] > 0) for s in row["cells"].values())
        ecpu = any(s and (s.get("engine_cpu_ms_total") is not None or s.get("engine_cpu_invalid"))
                   for s in row["cells"].values())   # not in older results
        cols = 13 + int(has_failures) + int(between) + 2 * int(ecpu)
        lines += [f"### {row['title']} (`{row['level']}`)", "",
                  ("| run | executions | ok | " + ("refused / failed | " if has_failures else "") + "QPS | "
                   + ("between queries | " if between else "")
                   + "p50 | p95 [95% CI] | p99 | queued p95 | lag p95 | peak running "
                  "/ queued | peak CPU | peak heap | GC | spill |"
                   + (" Engine CPU | Engine CPU / query |" if ecpu else "")),
                  "|---|" + "---:|" * cols]
        for e in es:
            s = row["cells"].get(e["label"])
            if not s:
                continue
            cl = s.get("cluster") or {}
            share = f" ({_pct(s['between_share'])})" if s.get("between_share") is not None else ""
            ecpu_cols = ""
            if ecpu:
                if s.get("engine_cpu_ms_total") is not None:
                    ecpu_tot = fmt_ms(s["engine_cpu_ms_total"])
                    ecpu_pq = fmt_ms(s.get("engine_cpu_ms_per_query"))
                elif s.get("engine_cpu_invalid"):
                    ecpu_tot = f"invalid ({_md(s['engine_cpu_invalid'][:60])})"
                    ecpu_pq = "–"
                else:
                    ecpu_tot = "not measured"
                    ecpu_pq = "not measured"
                ecpu_cols = f" {ecpu_tot} | {ecpu_pq} |"
            flags = []
            if s.get("disturbed"):
                flags.append("disturbed")
            elif failure_incomparable(s, max_fail):
                flags.append("not comparable")
            if s.get("stopped_early"):
                flags.append("stopped early")
            flag_txt = f" ({', '.join(flags)})" if flags else ""
            lines.append(
                f"| {_md(e['label'])}{flag_txt} | {s['executions']} | "
                f"{_pct(s.get('success_rate'))} | "
                f"{format_refusals(s) + ' | ' if has_failures else ''}"
                f"{s['qps']:.2f} | "
                f"{fmt_ms(s.get('between_ms')) + share + ' | ' if between else ''}"
                f"{_ci(s.get('wall_ms'), 50)} | {_ci(s.get('wall_ms'), 95)} | "
                f"{fmt_ms((s.get('wall_ms') or {}).get('p99'))} | {fmt_ms((s.get('queued_ms') or {}).get('p95'))} | "
                f"{fmt_ms((s.get('lag_ms') or {}).get('p95'))} | "
                f"{_n(cl.get('peak_running'))} / {_n(cl.get('peak_queued'))} | {_pct(cl.get('peak_cpu_load'))} | "
                f"{_pct(cl.get('peak_heap_frac'))} | {fmt_ms(cl.get('gc_ms'))} | {fmt_bytes(cl.get('spilled_bytes'))} |"
                f"{ecpu_cols}")
        lines.append("")
        for e in es:
            s = row["cells"].get(e["label"])
            notes = verdict(s, (e.get("compare") or {}).get(row["level"]), max_failure_share=max_fail) if s else []
            if notes:
                lines.append(f"- {_md(e['label'])}: " + "; ".join(notes))
        note = between_note([(_md(e["label"]), e["engine"], row["cells"].get(e["label"])) for e in es])
        if note:
            lines.append(f"- {note}")
        lines.append("")
        rg = [(e, g) for e in es for lv in e["levels"] if lv["name"] == row["level"] for g in resource_groups(e, lv)]
        if rg:
            lines += ["Resource groups (running and queued from telemetry samples; queries from the query events):", "",
                      ("| run | group | limits | peak / mean running | at limit | peak / mean queued | with queue | "
                      "queries | rejected | queued p50 / p95 | wall p95 | CPU |"),
                      "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
            for e, g in rg:
                q = g.get("queued_ms") or {}
                moved = f" ({g['from_other_group']} from another group)" if g.get("from_other_group") else ""
                lines.append(
                    f"| {_md(e['label'])} | `{_md(g['group'])}` | {_md(_fmt_limits(g.get('limits')))} | "
                    f"{_n(g.get('peak_running'))} / {_f(g.get('mean_running'))} | {_pct(g.get('time_at_limit'))} | "
                    f"{_n(g.get('peak_queued'))} / {_f(g.get('mean_queued'))} | {_pct(g.get('time_with_queue'))} | "
                    f"{g['queries']}{moved} | {g.get('rejected', 0)} | {fmt_ms(q.get('p50'))} / {fmt_ms(q.get('p95'))} | "
                    f"{fmt_ms((g.get('wall_ms') or {}).get('p95'))} | "
                    f"{fmt_ms(g.get('cpu_ms'))}{format_partial(g, 'cpu_ms')} |")
            lines.append("")
    if any(e.get("compare") for e in es):
        lines += ["### Compared with the original executions", "",
                  ("| run | level | matched | wall ratio p50 / p95 | 2x slower | newly failing | failing now and then "
                  "| rows differ | note |"), "|---|---|---:|---:|---:|---:|---:|---:|---|"]
        for e in es:
            for lv, c in (e.get("compare") or {}).items():
                wr = c.get("wall_ratio") or {}
                lines.append(f"| {_md(e['label'])} | {lv} | {c.get('matched', 0)} | "
                             f"{wr.get('p50', 0):.2f} / {wr.get('p95', 0):.2f} | {c.get('slower_2x', 0)} | "
                             f"{c.get('newly_failed', 0)} | {c.get('still_failing', 0)} | {c.get('rows_differ', 0)} | "
                             f"{_md(c.get('note') or '')} |")
        lines.append("")
    if any(e.get("skipped") for e in es):
        sk = es[0].get("skipped") or {}
        lines += ["Skipped (not replayed): " + ", ".join(f"{k} {v}" for k, v in sorted(sk.items())), ""]
    groups = group_rows(es)
    if groups:
        cpu = by_cpu(es)
        lines += [f"### SQL groups with the most {'CPU' if cpu else 'wall time'}", "",
                  "| group | " + " | ".join(_md(e["label"]) for e in es) + " | template |",
                  "|---|" + "---:|" * len(es) + "---|"]
        for g in groups:
            cells = []
            for e in es:
                c = g["cells"].get(e["label"])
                if not c:
                    cells.append("–")
                    continue
                orig = f", orig {c['orig_cpu_share'] * 100:.0f}%" if c.get("orig_cpu_share") is not None else ""
                cpu_pt = format_partial(c, "cpu_ms")
                cost = (f"CPU {fmt_ms(c['cpu_ms'])}{cpu_pt} ({c['cpu_share'] * 100:.0f}%{orig})" if cpu and "cpu_ms" in c else
                        f"wall {fmt_ms(c['wall_ms_total'])}")
                err_txt = ""
                if c["errors"]:
                    rej = c.get("rejected") or 0
                    other_err = max(0, c["errors"] - rej)
                    err_parts = []
                    if rej:
                        err_parts.append(f"{rej}/{c['count']} refused ({rej / c['count'] * 100:.0f}%)")
                    if other_err:
                        err_parts.append(f"{other_err}/{c['count']} err ({other_err / c['count'] * 100:.0f}%)")
                    err_txt = ", " + ", ".join(err_parts)
                cells.append(f"{c['count']}x, {cost}, p95 {fmt_ms(c.get('wall_ms_p95'))}{err_txt}")
            tpl = (g.get("template") or "")[:160]
            lines.append(f"| `{g['group']}` | " + " | ".join(cells) + f" | {('`' + _md(tpl) + '`') if tpl else ''} |")
        lines.append("")
    cfgs_for_sources = [{**e["config"], "id": e["label"]} for e in es if e.get("config")]
    lines += setting_sources_markdown(setting_source_rows(cfgs_for_sources))
    diff = profile_diff(es)
    if diff:
        lines += ["<details><summary>Cluster profile and settings that differ</summary>", "",
                  "| field | " + " | ".join(_md(e["label"]) for e in es) + " |", "|---|" + "---|" * len(es)]
        for d in diff[:80]:
            lines.append(f"| `{_md(d['key'])}` | " + " | ".join(
                html.escape(_md((d["values"].get(e["label"]) or "–")[:80])) for e in es) + " |")
        lines += ["", "</details>", ""]
    return "\n".join(lines) + "\n"


def _inline(text: str) -> str:
    s = html.escape(text)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)


def md_to_html(md: str) -> str:
    """The subset of Markdown the summaries use: headings, tables, lists, paragraphs, quotes, <details>."""
    out: list[str] = []
    table: list[list[str]] = []

    def flush() -> None:
        if table:
            head, *body = table
            out.append('<div class="tablewrap"><table class="t"><thead><tr>' +
                       "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead><tbody>" +
                       "".join("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in row) + "</tr>" for row in body) +
                       "</tbody></table></div>")
            table.clear()

    for line in md.splitlines():
        if line.startswith("|"):
            if re.fullmatch(r"\|[-:|\s]+", line.strip()):
                continue   # the header separator
            cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            table.append(cells)
            continue
        flush()
        if line.startswith(("<details>", "</details>")):
            out.append(line.replace("<summary>", "<summary>"))
        elif line.startswith("#"):
            level = min(4, len(line) - len(line.lstrip("#")) + 1)
            out.append(f"<h{level}>{_inline(line.lstrip('#').strip())}</h{level}>")
        elif line.startswith("- "):
            out.append(f"<div>• {_inline(line[2:])}</div>")
        elif line.startswith("> "):
            out.append(f'<div class="warn">{_inline(line[2:])}</div>')
        elif line.strip():
            out.append(f"<p>{_inline(line)}</p>")
    flush()
    return "\n".join(out)


def html_report(results: list[dict]) -> str:
    from . import _env

    es = entries(results)
    data = {"timelines": [timeline(e) for e in es]}
    md = markdown(results)
    return _env().get_template("load.html").render(
        r=results[0], results=results, page="run", root=None, repo=None, markdown=md, body=md_to_html(md),
        data_json=json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/"))


def write(result_paths: list[Path], out_html: Path | None = None, out_md: Path | None = None) -> None:
    results = [read_json(Path(p)) for p in result_paths]
    if out_md:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(markdown(results))
    if out_html:
        out_html.parent.mkdir(parents=True, exist_ok=True)
        out_html.write_text(html_report(results))


def same_workload(results_dir: Path, workload: str | None = None, same_as: Path | None = None,
                  labels: tuple[str, ...] = ()) -> list[Path]:
    """Result files under `results_dir` (any depth) of the workload `workload`, or of the run `same_as`;
    with `labels`, only runs that have all of them. Oldest first."""
    if same_as:
        workload = read_json(Path(same_as) if Path(same_as).is_file() else result_file(Path(same_as))
                             or Path(same_as) / "result.json")["workload_id"]
    found = []
    paths = list(Path(results_dir).rglob("result.json")) + list(Path(results_dir).rglob("result.json.gz"))
    for p in sorted(paths):
        try:
            r = read_json(p)
        except (OSError, ValueError):
            continue
        if r.get("workload_id") == workload and set(labels) <= set((r.get("annotations") or {}).get("labels") or []):
            found.append((r.get("started_at") or "", p))
    return [p for _, p in sorted(found)]


def _round(v: float | None, digits: int = 1) -> float | None:
    return None if v is None else round(v, digits)
