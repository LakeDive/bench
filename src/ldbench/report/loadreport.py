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

from .. import clusterprofile, stats
from ..util import read_json
from . import config_diff, fmt_bytes, fmt_ms

MAX_GROUPS = 15


def is_load(result: dict) -> bool:
    return (result.get("run_config") or {}).get("kind") in ("load", "replay")


def _short(run_id: str) -> str:
    return run_id.split("-")[0][4:13]   # MMDDTHHMM


def entries(results: list[dict]) -> list[dict]:
    multi = len(results) > 1
    out = []
    for r in results:
        configs = {c["id"]: c for c in r.get("configurations", [])}
        ann = r.get("annotations") or {}
        several = len(r.get("load_results") or {}) > 1
        for cid, res in (r.get("load_results") or {}).items():
            c = configs.get(cid, {})
            if multi:   # runs are told apart by time and name or labels, configurations by id
                parts = [_short(r["run_id"]), ann.get("name") or "+".join(ann.get("labels") or []) or None,
                         cid if several or not (ann.get("name") or ann.get("labels")) else None]
                label = " ".join(p for p in parts if p)
            else:
                label = cid
            out.append({"run_id": r["run_id"], "run_name": r.get("name"), "config_id": cid, "label": label,
                        "kind": (r.get("run_config") or {}).get("kind"), "version": c.get("version"),
                        "labels": ann.get("labels") or [], "notes": ann.get("notes"), "started_at": r["started_at"],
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
    if "users" in s:
        return f"{s['users']} users"
    return f"speed {s.get('speed', 1)}x, multiplier {s.get('multiplier', 1)}x"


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


def verdict(s: dict, compare: dict | None = None) -> list[str]:
    """Why a level did or did not hold: the rules of docs/how-to.md (load and replay)."""
    notes = []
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
    if st.get("not_started") or st.get("cancelled"):
        notes.append(f"{st.get('not_started', 0)} never started and {st.get('cancelled', 0)} were cancelled at the "
                     "drain timeout (the cluster or the harness, see lag and max_in_flight, could not keep up)")
    lag = (s.get("lag_ms") or {}).get("p95")
    if lag is not None and lag > 1000:
        notes.append(f"harness start lag p95 {fmt_ms(lag)}: the load generator was the limit, not the cluster")
    q, w = (s.get("queued_ms") or {}).get("p95"), (s.get("wall_ms") or {}).get("p95")
    if q and w and q > 0.25 * w:
        notes.append(f"queued time is {q / w * 100:.0f}% of p95 wall time (resource group or memory limits)")
    cl = s.get("cluster") or {}
    if (cl.get("peak_heap_frac") or 0) > 0.9:
        notes.append(f"heap reached {_pct(cl['peak_heap_frac'])} on a node")
    if cl.get("killed_oom"):
        notes.append(f"{cl['killed_oom']:.0f} queries killed for memory")
    if compare and compare.get("wall_ratio", {}).get("p50") and compare["wall_ratio"]["p50"] > 1.2:
        notes.append(f"median query took {compare['wall_ratio']['p50']:.2f}x its original time")
    if compare and compare.get("note"):
        notes.append(compare["note"])
    return notes


def timeline(e: dict) -> dict:
    """Series for the charts per level, as offsets (s) from the level's start: telemetry samples, and per-bucket
    completions and p95 latency from the events. The same level of two runs ran the same work, so their lines
    can be laid over each other."""
    out = {}
    for lv in e["levels"]:
        t0, t1 = lv["start"], lv["end"]
        tel = [{"t": round(s["ts"] - t0, 1), "running": s.get("running"), "queued": s.get("queued"),
                "cpu": s.get("cpu_load"), "heap": s.get("heap_used_max_frac"), "pool": s.get("pool_reserved_max_frac")}
               for s in e["telemetry"] if t0 - 5 <= s.get("ts", 0) <= t1 + 5]
        size = max(1, min(60, round((t1 - t0) / 30)))   # about 30 buckets per level
        buckets: dict[int, list[float]] = {}
        for ev in e["events"]:
            if ev.get("level") == lv["name"] and ev.get("status") == "ok" and "end" in ev:
                buckets.setdefault(int((ev["end"] - t0) // size), []).append(ev.get("wall_ms") or 0)
        lat = [{"t": b * size, "done": len(v) * 60 / size, "p95": stats.percentile(sorted(v), 95)}
               for b, v in sorted(buckets.items()) if b >= 0]
        out[lv["name"]] = {"telemetry": tel, "latency": lat, "groups": _group_series(e, t0, t1)}
    return {"label": e["label"], "levels": out}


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
    out_entries = []
    for e in es:
        tl = timeline(e)["levels"]
        out_entries.append({
            "label": e["label"], "run_id": e["run_id"], "config_id": e["config_id"], "version": e.get("version"),
            "labels": e["labels"], "notes": e.get("notes"), "started_at": e["started_at"],
            "levels": [{**lv, "summary": next((s for s in e["summary"] if s["level"] == lv["name"]), None),
                        "verdict": verdict(next((s for s in e["summary"] if s["level"] == lv["name"]), {}) or {},
                                           (e.get("compare") or {}).get(lv["name"])),
                        "resource_groups": resource_groups(e, lv),
                        "compare": (e.get("compare") or {}).get(lv["name"]),
                        "timeline": {"telemetry": _downsample(tl[lv["name"]]["telemetry"]),
                                     "latency": tl[lv["name"]]["latency"],
                                     "groups": {g: _downsample(v) for g, v in tl[lv["name"]]["groups"].items()}}}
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
            "names": [r.get("name") for r in results], "benchmark": r0.get("benchmark"), "load": r0.get("load"),
            "replay": r0.get("replay"), "machine": r0.get("machine"), "entries": out_entries,
            "profile_diff": profile_diff(es), "sql_templates": templates,
            "files": {"events": "events.csv", "telemetry": "telemetry.csv", "resource_groups": "resource_groups.csv",
                      "sql_groups": "sql_groups.csv", "result": "result.json"}}


def _csv(path: Path, rows: list[dict], first: tuple[str, ...] = ()) -> None:
    import csv

    keys = list(dict.fromkeys([*first, *(k for r in rows for k in r)]))
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})


def export(result_paths: list[Path], out: Path, max_events: int | None = None) -> list[Path]:
    """load.json plus CSV files (events, telemetry, resource groups, SQL groups) of one or more runs, for agents,
    notebooks and spreadsheets."""
    results = [read_json(Path(p)) for p in result_paths]
    out.mkdir(parents=True, exist_ok=True)
    a = analysis(results)
    (out / "load.json").write_text(json.dumps(a, separators=(",", ":"), default=str))
    events, tel, rgs, groups = [], [], [], []
    for e in entries(results):
        base = {"run_id": e["run_id"], "config_id": e["config_id"], "label": e["label"]}
        events += [{**base, **ev} for ev in e["events"]]
        for s in e["telemetry"]:
            row = {**base, **{k: v for k, v in s.items() if k not in ("groups", "states")}}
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
        groups += [{**base, **g} for g in e["groups"]]
    if max_events is not None:
        events = events[:max_events]
    files = [out / "load.json"]
    for name, rows, first in (("events.csv", events, ("run_id", "config_id", "level", "key", "group", "user", "status")),
                              ("telemetry.csv", tel, ("run_id", "config_id", "ts")),
                              ("resource_groups.csv", rgs, ("run_id", "config_id", "level", "group")),
                              ("sql_groups.csv", groups, ("run_id", "config_id", "group"))):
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
    names |= {ev["resource_group"] for ev in evs if ev.get("resource_group")}
    rows = []
    for g in sorted(names):
        running = [s["groups"][g][0] for s in samples if g in s["groups"]]
        queued = [s["groups"][g][1] for s in samples if g in s["groups"]]
        lim = limits.get(g) or {}
        hard = lim.get("hardConcurrencyLimit")
        gev = [ev for ev in evs if ev.get("resource_group") == g]
        ok = [ev for ev in gev if ev.get("status") == "ok"]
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
               "cpu_ms": round(sum(ev.get("cpu_ms") or 0 for ev in ok), 1)}
        moved = [ev for ev in gev if ev.get("orig_resource_group") and ev["orig_resource_group"] != g]
        if moved:
            row["from_other_group"] = len(moved)
        rows.append({k: v for k, v in row.items() if v is not None})
    return rows


def group_rows(es: list[dict]) -> list[dict]:
    if not es:
        return []
    top = [g["group"] for g in es[0]["groups"][:MAX_GROUPS]]
    for e in es[1:]:
        for g in e["groups"][:5]:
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


def markdown(results: list[dict]) -> str:
    es = entries(results)
    r0 = results[0]
    kind = (r0.get("run_config") or {}).get("kind")
    lines = [f"## ldbench {kind}: {' + '.join(r['name'] for r in results)}", ""]
    if kind == "load":
        b, ld = r0["benchmark"], r0.get("load") or {}
        lines.append(f"{b['title']} SF{b['scale_factor']}, layout `{b['layout']}`: users {ld.get('users')}, "
                     f"{ld.get('duration', 0):.0f} s per level after a {ld.get('ramp', 0):.0f} s ramp, "
                     f"think time {ld.get('think_time', 0):.0f} s, seed {ld.get('seed')}.")
    else:
        rp = r0.get("replay") or {}
        lines.append(f"Replay of `{rp.get('table')}` from {rp.get('from')} to {rp.get('to')} "
                     f"({rp.get('selected', '?')} queries after filters), identity `{rp.get('identity')}`.")
    lines += ["", f"Workload `{r0.get('workload_id')}`. Machine: {r0['machine'].get('display')}.", ""]
    wids = {r.get("workload_id") for r in results}
    if len(wids) > 1:
        lines += ["> **Warning:** these runs have different workloads; levels are not comparable.", ""]
    for e in es:
        missing = (e.get("config") or {}).get("overrides_not_applied")
        meta = [f"Trino {e['version']}" if e.get("version") else None,
                f"labels: {', '.join(e['labels'])}" if e["labels"] else None,
                f"notes: {e['notes']}" if e.get("notes") else None,
                ("**settings the benchmark needs that this cluster does not get** (an existing cluster keeps its "
                 f"own): `{json.dumps(missing)}`") if missing else None]
        lines.append(f"- **{_md(e['label'])}**: " + "; ".join(m for m in meta if m) if any(meta) else
                     f"- **{_md(e['label'])}**")
    lines.append("")
    for row in level_rows(es):
        lines += [f"### {row['title']} (`{row['level']}`)", "",
                  ("| run | executions | ok | QPS | p50 | p95 [95% CI] | p99 | queued p95 | lag p95 | peak running "
                  "/ queued | peak CPU | peak heap | GC | spill |"),
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for e in es:
            s = row["cells"].get(e["label"])
            if not s:
                continue
            cl = s.get("cluster") or {}
            lines.append(
                f"| {_md(e['label'])} | {s['executions']} | {_pct(s.get('success_rate'))} | {s['qps']:.2f} | "
                f"{_ci(s.get('wall_ms'), 50)} | {_ci(s.get('wall_ms'), 95)} | "
                f"{fmt_ms((s.get('wall_ms') or {}).get('p99'))} | {fmt_ms((s.get('queued_ms') or {}).get('p95'))} | "
                f"{fmt_ms((s.get('lag_ms') or {}).get('p95'))} | "
                f"{_n(cl.get('peak_running'))} / {_n(cl.get('peak_queued'))} | {_pct(cl.get('peak_cpu_load'))} | "
                f"{_pct(cl.get('peak_heap_frac'))} | {fmt_ms(cl.get('gc_ms'))} | {fmt_bytes(cl.get('spilled_bytes'))} |")
        lines.append("")
        for e in es:
            s = row["cells"].get(e["label"])
            notes = verdict(s, (e.get("compare") or {}).get(row["level"])) if s else []
            if notes:
                lines.append(f"- {_md(e['label'])}: " + "; ".join(notes))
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
                    f"{fmt_ms((g.get('wall_ms') or {}).get('p95'))} | {fmt_ms(g.get('cpu_ms'))} |")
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
        lines += ["### SQL groups with the most CPU", "",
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
                cells.append(f"{c['count']}x, CPU {fmt_ms(c['cpu_ms'])} ({c['cpu_share'] * 100:.0f}%{orig}), "
                             f"p95 {fmt_ms(c.get('wall_ms_p95'))}" + (f", {c['errors']} err" if c["errors"] else ""))
            tpl = (g.get("template") or "")[:160]
            lines.append(f"| `{g['group']}` | " + " | ".join(cells) + f" | {('`' + _md(tpl) + '`') if tpl else ''} |")
        lines.append("")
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
        workload = read_json(Path(same_as) if Path(same_as).is_file() else Path(same_as) / "result.json")["workload_id"]
    found = []
    for p in sorted(Path(results_dir).rglob("result.json")):
        try:
            r = read_json(p)
        except (OSError, ValueError):
            continue
        if r.get("workload_id") == workload and set(labels) <= set((r.get("annotations") or {}).get("labels") or []):
            found.append((r.get("started_at") or "", p))
    return [p for _, p in sorted(found)]
