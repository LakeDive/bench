"""Turn result files into comparisons, a Markdown summary and a self-contained HTML report."""

from __future__ import annotations

import html
import json
import statistics
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import benchmarks, command_cluster, stats, storageproxy, timeuse, validate
from .. import manifest as feature_manifest
from ..plans import query_plan_hash
from ..util import read_json

TEMPLATES = Path(__file__).with_name("templates")
SIGNIFICANT_CHANGE = 0.05   # report changes of at least 5% whose CI excludes "no change"
INPUT_CHANGE = 0.10         # report changes of at least 10% in bytes read from storage (scan pruning / pushdown)
MAX_LISTED = 15             # rows per list in the Markdown summary (issue comments stay readable)


def load_results(paths: list[Path]) -> dict:
    """Load one result file, or merge several into one view (configurations are prefixed
    with their run id). Timings from different machines are flagged as not comparable."""
    results = [read_json(Path(p)) for p in paths]
    if len(results) == 1:
        r = results[0]
        r["comparable"] = True
        return r
    merged = dict(results[0])
    merged["name"] = " + ".join(r["name"] for r in results)
    merged["run_id"] = "+".join(r["run_id"] for r in results)
    merged["configurations"], merged["queries"] = [], []
    counted = {}
    for r in results:
        prefix = r["run_id"].split("-")[0] + ":"
        for c in r["configurations"]:
            lay = c.get("layout") or (r.get("benchmark") or {}).get("layout")
            ds = (r.get("datasets") or {}).get(lay) or r.get("dataset") or {}
            merged["configurations"].append({**c, "id": prefix + c["id"], "run_id": r["run_id"],
                                             "storage": (r.get("settings") or {}).get("storage"),
                                             **({"dataset_id": ds.get("id"), "dataset_built_at": ds.get("built_at")}
                                                if ds.get("id") else {})})
        for cid, conf in ((r.get("storage_requests") or {}).get("configurations") or {}).items():
            counted[prefix + cid] = {**conf, "simulated_delay": r["storage_requests"].get("simulated_delay")}
        for q in r["queries"]:
            merged["queries"].append({**q, "config_id": prefix + q["config_id"]})
    merged["comparable"] = len({r["machine"]["fingerprint"] for r in results}) == 1 and len(
        {(r["benchmark"]["name"], r["benchmark"]["scale_factor"], r["benchmark"]["layout"]) for r in results}) == 1
    merged["machines"] = [r["machine"] for r in results]
    merged["settings"] = {k: v for k, v in results[0]["settings"].items() if k != "storage"}   # per configuration
    stopped = {r["run_id"]: bool(r.get("storage_requests_pending")) for r in results
               if not (r.get("storage_requests") or {}).get("configurations")}
    for key in ("storage_requests_pending", "time_use"):   # of the first run only
        merged.pop(key, None)
    merged["runs_without_plans"] = [r["run_id"] for r in results if not _captured_plans(r)]
    merged["storage_requests"] = {"configurations": counted, "not_counted": stopped}
    return merged


def _captured_plans(result: dict) -> bool:
    return (result.get("run_config") or {}).get("capture_plans") is not False


def _plans_timing(result: dict) -> str:
    """When query plans were captured: 'after', 'before', or 'none' (old results without the field took them before)."""
    if _no_plans(result) is not None:
        return "none"
    val = (result.get("settings") or {}).get("plans_timing") or (result.get("run_config") or {}).get("plans_timing")
    if val in ("after", "before", "none"):
        return str(val)
    return "before"


def _plans_note(result: dict) -> str:
    if note := _no_plans(result):
        return note
    timing = _plans_timing(result)
    if timing == "after":
        return "Query plans were taken after the last timed execution."
    if timing == "before":
        return "Query plans were taken before the first execution."
    return "Query plans were not captured in this run, so it is not known whether they changed."


def _parse_size_bytes(val: Any) -> int | None:
    """Parse a memory string like '4g', '512m', '4294967296' into bytes; None if unlimited or unparseable."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val) if val > 0 else None
    s = str(val).strip().lower()
    if not s or s in ("none", "null", "unlimited", "max"):
        return None
    import re as _re

    m = _re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgt]i?b?|b)?", s)
    if not m:
        return None
    n = float(m.group(1))
    unit = (m.group(2) or "b").rstrip("b").rstrip("i")
    mult = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}.get(unit)
    return int(n * mult) if mult else None


def _fmt_mem_gib(n: int) -> str:
    for unit, size in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if n >= size:
            v = n / size
            return f"{v:.0f} {unit}" if abs(v - round(v)) < 0.05 else f"{v:.1f} {unit}"
    return f"{n} B"


def _engine_cpu_targets(c: dict) -> list[dict]:
    targets = ((c.get("cpu_meter") or {}).get("targets") or [])
    non_sidecar = [t for t in targets if t.get("role") != "sidecar"]
    return non_sidecar or targets


def _effective_memory(c: dict) -> tuple[tuple[str, Any], str] | None:
    targets = [t for t in _engine_cpu_targets(c) if t.get("memory_max") is not None]
    eff_res = (c.get("effective_config") or {}).get("resources")
    if targets:
        vals = [None if str(t["memory_max"]).strip() == "max" else _parse_size_bytes(t["memory_max"]) for t in targets]
        if all(v is not None for v in vals):
            total = sum(vals)
            if len(vals) == 1:
                return (("bytes", total), _fmt_mem_gib(total))
            if len(set(vals)) == 1:
                return (("bytes", total), f"{len(vals)}x {_fmt_mem_gib(vals[0])} ({_fmt_mem_gib(total)} total)")
            return (("bytes", total), " + ".join(_fmt_mem_gib(v) for v in vals))
        if all(v is None for v in vals):
            if isinstance(eff_res, dict) and (b := _parse_size_bytes(eff_res.get("memory"))):
                return (("soft_bytes", b), f"{_fmt_mem_gib(b)} (no cgroup limit)")
            return (("unlimited", None), "no memory limit")
        parts = [_fmt_mem_gib(v) if v is not None else "no limit" for v in vals]
        return (("mixed", tuple(vals)), ", ".join(parts))
    if eff_res == "managed externally":
        return (("external", None), "managed externally")
    if isinstance(eff_res, dict):
        if b := _parse_size_bytes(eff_res.get("memory")):
            return (("bytes", b), _fmt_mem_gib(b))
        return (("unlimited", None), "no memory limit")
    return None


def _effective_cpus(c: dict) -> tuple[tuple[str, Any], str] | None:
    targets = [t for t in _engine_cpu_targets(c) if t.get("cpu_max") is not None]
    eff_res = (c.get("effective_config") or {}).get("resources")
    if targets:
        vals: list[float | None] = []
        for t in targets:
            parts = str(t["cpu_max"]).strip().split()
            if len(parts) == 2 and parts[0] != "max" and parts[0].isdigit() and parts[1].isdigit() and int(parts[1]) > 0:
                vals.append(int(parts[0]) / int(parts[1]))
            else:
                vals.append(None)
        if all(v is not None for v in vals):
            total = round(sum(vals), 3)
            if len(vals) == 1:
                return (("cpus", total), f"{total:g} CPUs")
            return (("cpus", total), f"{len(vals)}x {vals[0]:g} CPUs ({total:g} total)"
                    if len(set(vals)) == 1 else f"{total:g} CPUs total")
        if all(v is None for v in vals):
            if isinstance(eff_res, dict) and eff_res.get("cpus") is not None:
                try:
                    n = round(float(eff_res["cpus"]), 3)
                    return (("soft_cpus", n), f"{n:g} CPUs (no cgroup limit)")
                except (TypeError, ValueError):
                    pass
            return (("unlimited", None), "no CPU limit")
        parts = [f"{v:g} CPUs" if v is not None else "no limit" for v in vals]
        return (("mixed", tuple(vals)), ", ".join(parts))
    if eff_res == "managed externally":
        return (("external", None), "managed externally")
    if isinstance(eff_res, dict):
        if eff_res.get("cpus") is not None:
            try:
                n = round(float(eff_res["cpus"]), 3)
                return (("cpus", n), f"{n:g} CPUs")
            except (TypeError, ValueError):
                pass
        return (("unlimited", None), "no CPU limit")
    return None


def _effective_servers(c: dict) -> tuple[tuple[str, Any], str] | None:
    cl = (c.get("effective_config") or {}).get("cluster") or {}
    nodes = cl.get("nodes")
    workers = cl.get("workers")
    if isinstance(nodes, int) and nodes > 0:
        w = f" ({workers} worker{'s' if workers != 1 else ''})" if isinstance(workers, int) and workers > 0 else ""
        return (("nodes", nodes), f"{nodes} server{'s' if nodes != 1 else ''}{w}")
    if isinstance(workers, int) and workers >= 0:
        n = 1 + workers
        w = f" ({workers} worker{'s' if workers != 1 else ''})" if workers > 0 else ""
        return (("nodes", n), f"{n} server{'s' if n != 1 else ''}{w}")
    targets = _engine_cpu_targets(c)
    if (c.get("cpu_meter") or {}).get("measured") and targets:
        n = len(targets)
        return (("nodes", n), f"{n} server{'s' if n != 1 else ''}")
    return None


def _effective_dataset(c: dict, result: dict) -> tuple[tuple[str, Any], str] | None:
    lay = c.get("layout")
    ds_id = c.get("dataset_id")
    built = c.get("dataset_built_at")
    if not ds_id and lay and isinstance(result.get("datasets"), dict) and lay in result["datasets"]:
        ds = result["datasets"][lay] or {}
        ds_id = ds.get("id")
        built = ds.get("built_at")
    if ds_id:
        lbl = f"{ds_id}" + (f" ({lay})" if lay and lay not in str(ds_id) else "")
        return (("ds", (ds_id, built, lay)), lbl)
    if lay:
        return (("layout", lay), f"layout `{lay}`")
    return None


def fairness_warnings(result: dict, configs: list[dict]) -> list[dict]:
    """Detect unequal effective CPU, memory, server count, or table data across configurations."""
    if len(configs) < 2:
        return []
    checks = [
        ("memory", lambda c: _effective_memory(c)),
        ("CPU", lambda c: _effective_cpus(c)),
        ("servers", lambda c: _effective_servers(c)),
        ("table data", lambda c: _effective_dataset(c, result)),
    ]
    warnings: list[dict] = []
    for dim, fn in checks:
        seen = {c["id"]: fn(c) for c in configs}
        known = {cid: v for cid, v in seen.items() if v is not None}
        if not known:
            continue
        keys = {v[0] for v in known.values()}
        if len(keys) > 1 or (len(known) < len(configs) and len(known) > 0):
            vals = {c["id"]: (seen[c["id"]][1] if seen[c["id"]] is not None else "unknown") for c in configs}
            detail = "; ".join(f"`{cid}` = {lbl}" for cid, lbl in vals.items())
            warnings.append({"dimension": dim, "detail": detail, "values": vals})
    return warnings


def fairness_markdown(warnings: list[dict]) -> list[str]:
    if not warnings:
        return []
    lines = ["> **Warning: unequal limits or conditions** — configurations in the table below did not run under the same limits:"]
    for w in warnings:
        lines.append(f"> - **{w['dimension']}**: {w['detail']}")
    lines.append("")
    return lines


def _is_safe_http_url(url: str) -> bool:
    if any(c.isspace() for c in url):
        return False
    parsed = urlsplit(url)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _format_source(src: dict | None) -> tuple[str, str]:
    """Return (markdown_text, plain_text) for a setting source dict, or ('source not given', 'source not given')."""
    if not isinstance(src, dict):
        return "source not given", "source not given"
    url = src.get("url") or src.get("link")
    date = src.get("date")
    note = src.get("note")
    md_parts, plain_parts = [], []
    if url:
        u = str(url).strip()
        if _is_safe_http_url(u):
            md_parts.append(f"[{u}]({u})")
        else:
            md_parts.append(html.escape(u))
        plain_parts.append(u)
    if date:
        md_parts.append(f"({date})")
        plain_parts.append(f"({date})")
    if note:
        md_parts.append(f"— {note}")
        plain_parts.append(f"— {note}")
    return (" ".join(md_parts) or "source not given"), (" ".join(plain_parts) or "source not given")


def _lookup_setting_source(sources: dict, qualified: str, bare: str) -> dict | None:
    for k in (qualified, qualified.replace(".", " / "), bare):
        if k in sources:
            return sources[k]
    return None


def setting_source_rows(configs: list[dict]) -> list[dict]:
    """Every configured engine setting (from `overrides`) with its source (link + date) or 'source not given'."""
    rows: list[dict] = []
    for c in configs:
        ov = c.get("overrides") or {}
        sources = c.get("setting_sources") or {}
        items: list[tuple[str, str, Any]] = []
        for k, v in (ov.get("config") or {}).items():
            items.append((f"config.{k}", k, v))
        for k, v in (ov.get("session") or {}).items():
            items.append((f"session.{k}", k, v))
        for cat, props in (ov.get("catalog") or {}).items():
            for k, v in (props or {}).items():
                items.append((f"catalog.{cat}.{k}", k, v))
        for opt in ov.get("jvm") or []:
            key = str(opt).split("=", 1)[0]
            items.append((f"jvm.{key}", key, opt))
        if ov.get("resource_groups") and "resource_groups" in sources:
            items.append(("resource_groups", "resource_groups", "configured"))
        for qualified, bare, val in items:
            src = _lookup_setting_source(sources, qualified, bare)
            md_src, plain_src = _format_source(src)
            rows.append({
                "config": c["id"], "setting": qualified, "value": str(val),
                "source": src, "source_md": md_src, "source_text": plain_src,
                "missing_source": src is None,
            })
    return rows


def setting_sources_markdown(rows: list[dict]) -> list[str]:
    if not rows:
        return []
    lines = ["**Engine settings and sources:**", "",
             "| configuration | setting | value | source |", "|---|---|---|---|"]
    for r in rows:
        val = html.escape(r["value"].replace("|", "\\|").replace("\n", " "))
        src_md = r["source_md"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {r['config']} | `{r['setting']}` | `{val}` | {src_md} |")
    lines.append("")
    return lines


def round_summaries(result: dict, configs: list[dict], common_queries: list[str]) -> list[dict]:
    """Per-round totals over common queries (wall_ms, total_cpu_ms, engine_cpu_ms) and execution order."""
    order_map = {r["round"]: list(r.get("order") or []) for r in (result.get("rounds") or []) if "round" in r}
    exec_rounds = {e.get("round") for q in result.get("queries") or [] for e in q.get("executions") or []
                   if e.get("round") is not None and not e.get("warmup") and e.get("ok")}
    round_nums = sorted(set(order_map) | exec_rounds)
    if len(round_nums) <= 1:
        return []
    by = {(q["config_id"], q["query"]): q for q in result.get("queries") or []}
    qids = common_queries or list(dict.fromkeys(q["query"] for q in result.get("queries") or []))
    out: list[dict] = []
    for rnd in round_nums:
        per_cfg: dict[str, dict] = {}
        for c in configs:
            cid = c["id"]
            walls, cpus, ecpus = [], [], []
            for qid in qids:
                q = by.get((cid, qid))
                if not q:
                    continue
                evs = [e for e in q.get("executions") or []
                       if e.get("round") == rnd and not e.get("warmup") and e.get("ok")]
                if not evs:
                    continue
                walls.append(statistics.median(e["wall_ms"] for e in evs))
                c_vals = [e["stats"]["total_cpu_ms"] for e in evs
                          if isinstance((e.get("stats") or {}).get("total_cpu_ms"), (int, float))]
                if c_vals:
                    cpus.append(statistics.median(c_vals))
                e_vals = [e["stats"]["engine_cpu_ms"] for e in evs
                          if isinstance((e.get("stats") or {}).get("engine_cpu_ms"), (int, float))]
                if e_vals:
                    ecpus.append(statistics.median(e_vals))
            per_cfg[cid] = {
                "wall_ms": round(sum(walls), 3) if walls else None,
                "cpu_ms": round(sum(cpus), 3) if cpus and len(cpus) == len(walls) else None,
                "engine_cpu_ms": round(sum(ecpus), 3) if ecpus and len(ecpus) == len(walls) else None,
                "queries": len(walls),
            }
        out.append({"round": rnd, "order": order_map.get(rnd), "configs": per_cfg})
    return out


def _measured(q: dict, metric: str) -> list[float]:
    out = []
    for e in q.get("executions", []):
        if e.get("warmup") or not e.get("ok"):
            continue
        v = e["wall_ms"] if metric == "wall_ms" else e.get("stats", {}).get(metric)
        if v is not None:
            out.append(v)
    return out


def cold_and_warm(result: dict, configs: list[dict]) -> dict:
    """Median wall time of each query's first execution on a fresh engine (one per round) and of the measured ones
    after it: {"queries": {query: {config id: {"cold_ms", "warm_ms"}}}, "totals": {config id: ...}} over the queries
    that have both everywhere. `summary` is not touched: without warmups it includes the first execution. An existing
    cluster is not fresh, so its configurations are left out."""
    ids = [c["id"] for c in configs
           if ((c.get("effective_config") or {}).get("cluster") or {}).get("type") not in (None, "external")]
    queries: dict[str, dict] = {}
    for q in result["queries"]:
        done = [e for e in q.get("executions") or [] if e.get("ok") and q["config_id"] in ids]
        cold = [e["wall_ms"] for e in done if e.get("rep") == 0]
        warm = [e["wall_ms"] for e in done if e.get("rep") and not e.get("warmup")]
        if cold and warm and min(warm) > 0 and q["status"] == "ok":
            queries.setdefault(q["query"], {})[q["config_id"]] = {"cold_ms": statistics.median(cold),
                                                                  "warm_ms": statistics.median(warm)}
    common = [cells for cells in queries.values() if len(cells) == len(ids)]
    totals = {cid: {k: sum(cells[cid][k] for cells in common) for k in ("cold_ms", "warm_ms")}
              for cid in ids} if common else {}
    return {"queries": queries, "totals": totals, "common_queries": len(common)}


def _cold_markdown(cw: dict, plans: bool) -> list[str]:
    """`plans`: the run read query plans, so the first execution was not the first use of the metadata."""
    if not cw["totals"]:
        return []
    ids = list(cw["totals"])

    def times(c: dict | None) -> str:
        return f"{fmt_ms(c['cold_ms'])} / {fmt_ms(c['warm_ms'])} ({c['cold_ms'] / c['warm_ms']:.1f}x)" if c else "–"

    return ["<details><summary>First execution vs warm (wall time)</summary>", "",
            ("The first execution of each query on a freshly started engine (median over rounds) / the measured "
             "executions after it. "
             + ("Its plan was read just before in the first round, and earlier" if plans else "Earlier")
             + " queries may have "
             "filled caches for the same tables, so this is not a cold start of the engine."), "",
            "| query | " + " | ".join(ids) + " |", "|---|" + "---|" * len(ids),
            f"| **total ({cw['common_queries']} common queries)** | "
            + " | ".join(times(cw["totals"][i]) for i in ids) + " |",
            *(f"| {q} | " + " | ".join(times(cells.get(i)) for i in ids) + " |" for q, cells in cw["queries"].items()),
            "", "</details>", ""]


def _plan_changes(cells: list[dict], any_plan: bool) -> int | None:
    """How many plans of a configuration changed; None when no query has a plan on both sides. With plans but
    nothing to compare them with, e.g. when a configuration did not start, it is 0."""
    compared = [c["plan_changed"] for c in cells if "plan_changed" in c]
    known = [changed for changed in compared if changed is not None]
    return sum(known) if known or (any_plan and not compared) else None


def _median(q: dict | None, metric: str) -> float | None:
    if not q:
        return None
    s = q.get("summary", {}).get(metric)
    return s["median"] if s else None


def _compare_answers(answers: dict[str, dict], engines: dict[str, str], sql: str) -> dict:
    """`answers`: configuration -> `result` record of the configurations that ran a query. Configurations of one
    engine must have the same fingerprint; engines are compared through one configuration each, with the verdict of
    the run (runner.compare_engines) or, for results of separate runs, from the rows that were kept."""
    differ, details, unknown = False, [], []
    first: dict[str, tuple[str, dict]] = {}
    for cid, res in answers.items():
        same = first.setdefault(engines[cid], (cid, res))[1]
        differ = differ or same["fingerprint"] != res["fingerprint"]
    (ref_id, ref), *others = first.values() if first else [(None, None)]
    for cid, res in others:
        verdict = next((r["agreement"] for r, other in ((res, ref_id), (ref, cid))
                        if r.get("agreement") and other.endswith(r["agreement"]["with"])), None) \
            or validate.compare_results(res, ref, sql)
        if verdict["status"] != "match":
            (details if verdict["status"] == "mismatch" else unknown).append(
                f"{cid} vs {ref_id}: {verdict.get('detail', '')}")
    out: dict[str, Any] = {"results_differ": differ or bool(details)}
    if details:
        out["difference"] = details
    if unknown:
        out["not_compared"] = unknown
    return out


def _several_engines(a: dict) -> bool:
    return len({c.get("engine") or "trino" for c in a["configs"]}) > 1


def _sum(values: list[float | None]) -> float | None:
    """None when no query reported the metric (an engine that does not have it), not 0."""
    return None if values and all(v is None for v in values) else sum(v or 0 for v in values)


def _sum_complete(values: list[float | None]) -> float | None:
    """None when there are no values or any query is missing/invalid — never turns missing into 0."""
    return sum(values) if values and all(v is not None for v in values) else None


def _role_medians(q: dict | None) -> dict[str, float]:
    """Median per-role engine CPU (ms) across measured ok executions of one query."""
    if not q:
        return {}
    by_role: dict[str, list[float]] = {}
    for e in q.get("executions") or []:
        if e.get("warmup") or not e.get("ok"):
            continue
        ec = e.get("engine_cpu") or {}
        if ec.get("invalid"):
            continue
        for role, ms in (ec.get("by_role") or {}).items():
            if isinstance(ms, (int, float)):
                by_role.setdefault(role, []).append(float(ms))
    return {role: statistics.median(vals) for role, vals in by_role.items() if vals}


def analyze(result: dict, baseline: str | None = None) -> dict:
    configs = [c for c in result["configurations"] if "start_error" not in c]
    failed_configs = [c for c in result["configurations"] if "start_error" in c]
    if not configs:
        return {"configs": [], "failed_configs": failed_configs, "baseline": None, "queries": [], "totals": {},
                "changes": [], "cpu_changes": [], "engine_cpu_changes": [], "input_changes": [],
                "common_queries": 0, "config_diff": []}
    base = baseline or configs[0]["id"]
    engines = {c["id"]: c.get("engine") or "trino" for c in configs}
    by = {(q["config_id"], q["query"]): q for q in result["queries"]}
    qids = list(dict.fromkeys(q["query"] for q in result["queries"]))
    rows, changes, cpu_changes, engine_cpu_changes, input_changes = [], [], [], [], []
    all_ok = []
    for qid in qids:
        cells = {}
        bq = by.get((base, qid))
        for c in configs:
            q = by.get((c["id"], qid))
            if not q:
                cells[c["id"]] = None
                continue
            cell = {
                "status": q["status"], "error": q.get("error"),
                "validation": (q.get("validation") or {}).get("status"),
                "median_ms": _median(q, "wall_ms"),
                "cv": (q["summary"].get("wall_ms") or {}).get("cv"),
                "cpu_ms": _median(q, "total_cpu_ms"),
                "engine_cpu_ms": _median(q, "engine_cpu_ms"),
                "engine_cpu_by_role": _role_medians(q),
                "input_bytes": _median(q, "physical_input_bytes"),
                "input_rows": _median(q, "physical_input_positions"),
                "peak_mem": _median(q, "peak_user_memory_reservation_bytes"),
                "plan_hash": query_plan_hash(q),
                "fingerprint": (q.get("result") or {}).get("fingerprint"),
                "override": q.get("override"),
            }
            if c["id"] != base and bq and q["status"] == "ok" and bq["status"] == "ok":
                cell["ratio"] = stats.ratio_ci(_measured(bq, "wall_ms"), _measured(q, "wall_ms"))
                cell["cpu_ratio"] = stats.ratio_ci(_measured(bq, "total_cpu_ms"), _measured(q, "total_cpu_ms"))
                cell["engine_cpu_ratio"] = stats.ratio_ci(_measured(bq, "engine_cpu_ms"),
                                                          _measured(q, "engine_cpu_ms"))
                bi, hi = _median(bq, "physical_input_bytes"), cell["input_bytes"]
                cell["input_ratio"] = (hi / bi) if bi and hi is not None else None
                bp = query_plan_hash(bq)
                hp = cell["plan_hash"]   # None: not known; plans of two engines are not one changed plan
                cell["plan_changed"] = (bp != hp and engines[c["id"]] == engines[base]) if bp and hp else None
                r = cell["ratio"]
                if r and r["significant"] and abs(r["ratio"] - 1) >= SIGNIFICANT_CHANGE:
                    changes.append({"query": qid, "config": c["id"], "ratio": r["ratio"], "low": r["low"],
                                    "high": r["high"], "plan_changed": cell["plan_changed"]})
                # CPU time is what Trino's own release benchmarks (Benchto) flag regressions on: it is less
                # sensitive to noisy neighbours than wall time
                r = cell["cpu_ratio"]
                if r and r["significant"] and abs(r["ratio"] - 1) >= SIGNIFICANT_CHANGE:
                    cpu_changes.append({"query": qid, "config": c["id"], "ratio": r["ratio"], "low": r["low"],
                                        "high": r["high"], "plan_changed": cell["plan_changed"]})
                r = cell["engine_cpu_ratio"]
                if r and r["significant"] and abs(r["ratio"] - 1) >= SIGNIFICANT_CHANGE:
                    engine_cpu_changes.append({"query": qid, "config": c["id"], "ratio": r["ratio"], "low": r["low"],
                                               "high": r["high"], "plan_changed": cell["plan_changed"]})
                # bytes read from storage do not depend on timing noise: a change means pruning or pushdown changed
                if cell["input_ratio"] is not None and abs(cell["input_ratio"] - 1) >= INPUT_CHANGE:
                    input_changes.append({"query": qid, "config": c["id"], "ratio": cell["input_ratio"],
                                          "base_bytes": bi, "bytes": hi, "plan_changed": cell["plan_changed"]})
            cells[c["id"]] = cell
        answers = {cid: by[(cid, qid)]["result"] for cid, v in cells.items()
                   if v and v.get("fingerprint") and v["status"] == "ok"}
        ok_everywhere = all(v and v["status"] == "ok" for v in cells.values())
        if ok_everywhere:
            all_ok.append(qid)
        sql = next((q["sql"] for (_, name), q in by.items() if name == qid and q.get("sql")), "")
        rows.append({"query": qid, "cells": cells, **_compare_answers(answers, engines, sql),
                     "ok_everywhere": ok_everywhere})

    totals = {}
    any_plan = any(v and v["plan_hash"] for r in rows for v in r["cells"].values())
    for c in configs:
        cid = c["id"]
        medians = [r["cells"][cid]["median_ms"] for r in rows if r["query"] in all_ok]
        ratios = [r["cells"][cid]["ratio"]["ratio"] for r in rows
                  if r["query"] in all_ok and r["cells"][cid] and r["cells"][cid].get("ratio")]
        cpu_ratios = [r["cells"][cid]["cpu_ratio"]["ratio"] for r in rows
                      if r["query"] in all_ok and r["cells"][cid] and r["cells"][cid].get("cpu_ratio")]
        engine_cpu_ratios = [r["cells"][cid]["engine_cpu_ratio"]["ratio"] for r in rows
                             if r["query"] in all_ok and r["cells"][cid] and r["cells"][cid].get("engine_cpu_ratio")]
        ecpu_vals = [r["cells"][cid]["engine_cpu_ms"] for r in rows if r["query"] in all_ok]
        total_ecpu = _sum_complete(ecpu_vals)
        role_totals: dict[str, float] = {}
        if total_ecpu is not None:
            for r in rows:
                if r["query"] in all_ok and r["cells"][cid]:
                    for role, ms in (r["cells"][cid].get("engine_cpu_by_role") or {}).items():
                        role_totals[role] = role_totals.get(role, 0.0) + ms
        invalid_reasons: list[str] = []
        for q in result["queries"]:
            if q.get("config_id") != cid:
                continue
            for ex in q.get("executions") or []:
                if not ex.get("warmup") and ex.get("ok") and (ex.get("engine_cpu") or {}).get("invalid"):
                    invalid_reasons.append(str((ex.get("engine_cpu") or {}).get("reason") or "invalid"))
        statuses = [r["cells"][cid]["status"] for r in rows if r["cells"][cid]]
        validations = [r["cells"][cid]["validation"] for r in rows if r["cells"][cid]]
        totals[cid] = {
            "total_ms": sum(m for m in medians if m is not None),
            "total_cpu_ms": _sum([r["cells"][cid]["cpu_ms"] for r in rows if r["query"] in all_ok]),
            "total_engine_cpu_ms": total_ecpu,
            "engine_cpu_by_role": {k: round(v, 3) for k, v in role_totals.items()} if role_totals else None,
            "engine_cpu_invalid_count": len(invalid_reasons),
            "engine_cpu_invalid_reasons": list(dict.fromkeys(invalid_reasons))[:5],
            "total_input_bytes": _sum([r["cells"][cid]["input_bytes"] for r in rows if r["query"] in all_ok]),
            "geomean_ratio": stats.geomean(ratios) if cid != base else 1.0,
            "cpu_geomean_ratio": stats.geomean(cpu_ratios) if cid != base else 1.0,
            "engine_cpu_geomean_ratio": stats.geomean(engine_cpu_ratios) if cid != base else 1.0,
            "ok": statuses.count("ok"), "error": statuses.count("error"),
            "wrong_result": statuses.count("wrong_result"),
            "validated": validations.count("match"),
            "no_reference": validations.count("no-reference"),
            "plan_changes": _plan_changes([r["cells"][cid] or {} for r in rows], any_plan),
        }
    changes.sort(key=lambda x: x["ratio"])
    cpu_changes.sort(key=lambda x: x["ratio"])
    engine_cpu_changes.sort(key=lambda x: x["ratio"])
    input_changes.sort(key=lambda x: x["ratio"])
    return {"configs": configs, "failed_configs": failed_configs, "baseline": base, "queries": rows,
            "totals": totals, "changes": changes, "cpu_changes": cpu_changes,
            "engine_cpu_changes": engine_cpu_changes, "input_changes": input_changes,
            "common_queries": len(all_ok),
            "config_diff": config_diff(configs),
            "rounds": round_summaries(result, configs, all_ok),
            "fairness_warnings": fairness_warnings(result, configs),
            "setting_sources": setting_source_rows(configs)}


def _flatten(d: Any, prefix: str = "") -> dict[str, str]:
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}{k}" if not prefix else f"{prefix} / {k}"))
    elif isinstance(d, list):
        out[prefix] = ", ".join(map(str, d))
    else:
        out[prefix] = str(d)
    return out


def _jvm_options(lines: list[str]) -> dict[str, str]:
    out = {}
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        key, sep, val = ln.partition("=")
        out[key] = val if sep else "set"
    return out


def config_diff(configs: list[dict]) -> list[dict]:
    """Effective settings that differ between configurations (catalog, config.properties,
    JVM, session). Shows exactly what changed between versions and variants."""
    flat = {c["id"]: _flatten({"catalog": c.get("effective_config", {}).get("catalogs", {}),
                               "config.properties": c.get("effective_config", {}).get("config.properties", {}),
                               "settings": c.get("effective_config", {}).get("settings", {}),
                               "session": c.get("session", {}),
                               "resource groups": (c.get("overrides") or {}).get("resource_groups") or {},
                               "jvm.config": _jvm_options(c.get("effective_config", {}).get("jvm.config", []))})
            for c in configs}
    keys = sorted({k for f in flat.values() for k in f})
    rows = []
    for k in keys:
        vals = {cid: f.get(k) for cid, f in flat.items()}
        if len(set(vals.values())) > 1:
            rows.append({"key": k, "values": vals})
    return rows


def fmt_ms(v: float | None) -> str:
    if v is None:
        return "–"
    return f"{v / 1000:.2f} s" if v >= 1000 else f"{v:.0f} ms"


def fmt_bytes(v: float | None) -> str:
    if v is None:
        return "–"
    for unit, size in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if v >= size:
            return f"{v / size:.1f} {unit}"
    return f"{v:.0f} B"


def fmt_ratio(r: dict | None) -> str:
    if not r:
        return "–"
    pct = (r["ratio"] - 1) * 100
    s = f"{pct:+.1f}%"
    if r.get("low") is not None:
        s += f" [{(r['low'] - 1) * 100:+.0f}%, {(r['high'] - 1) * 100:+.0f}%]"
    return s


def disclaimer(benchmark: str, recorded: str | None = None) -> str:
    """The results notice a benchmark's definition asks for (benchmark.yaml `disclaimer`), or the copy recorded in
    result.json when the benchmark came from a plugin that is not installed here."""
    try:
        text = benchmarks.load(benchmark).disclaimer
    except ValueError:
        text = recorded or ""
    return text or "Results are derived from TPC benchmarks and are not comparable to published TPC results."


def _label(c: dict) -> str:
    return c["id"] + (f" ({c['version']})" if c.get("version") else "")


def _machines(result: dict) -> str:
    """The machine of a run; of a merged report every different one."""
    machines = result.get("machines") or [result["machine"]]
    return "; ".join(dict.fromkeys(str(m.get("display")) for m in machines))


def _engine_cpu_notes(configs: list[dict], totals: dict[str, dict]) -> list[str]:
    """Summarize what cgroup v2 CPU measurement counted, per-role breakdown, and idle CPU rate
    (shown beside the query CPU, never subtracted), or why it was not measured."""
    lines: list[str] = []
    for c in configs:
        cm = c.get("cpu_meter")
        t = totals.get(c["id"], {})
        if not cm:
            if t.get("total_engine_cpu_ms") is not None:
                continue
            continue
        if not cm.get("measured"):
            why = cm.get("reason") or "not available"
            lines.append(f"- **{c['id']}** Engine CPU: not measured ({why})")
            continue
        targets = cm.get("targets") or []
        counted = ", ".join(f"{x['name']} ({x['role']}{', pod' if x.get('pod') else ''})" for x in targets)
        parts = [f"counted: {counted}" if counted else "counted: engine cgroup"]
        if roles := t.get("engine_cpu_by_role"):
            parts.append("by role: " + ", ".join(f"{r} {fmt_ms(ms)}" for r, ms in sorted(roles.items())))
        if cm.get("idle_cpu_ms_per_s") is not None:
            parts.append(f"idle: {cm['idle_cpu_ms_per_s']:.1f} ms/s (not subtracted)")
        if t.get("engine_cpu_invalid_count"):
            reasons = "; ".join(t.get("engine_cpu_invalid_reasons") or ["invalid"])
            parts.append(f"{t['engine_cpu_invalid_count']} invalid execution(s): {reasons}")
        lines.append(f"- **{c['id']}** Engine CPU: " + "; ".join(parts))
    if not lines:
        return []
    return ["**External CPU measurement (`engine_cpu_ms`):**", "", *lines, ""]


def _no_plans(result: dict) -> str | None:
    without = result.get("runs_without_plans")
    if without or (without is None and not _captured_plans(result)):
        runs = f"in {', '.join(without)}" if without else "in this run"
        return f"Query plans were not captured {runs}, so it is not known whether they changed."
    return None


def markdown(result: dict, a: dict) -> str:
    b = result["benchmark"]

    def plan_changed(ch: dict) -> str:
        if ch["plan_changed"] is None:
            return "not captured"
        return "yes" if ch["plan_changed"] else ""

    lines = [f"## ldbench: {result['name']}", "",
             (f"{b['title']} SF{b['scale_factor']}, layout `{b['layout']}`, "
             f"{result['settings']['repetitions']} measured runs per query "
             f"({result['settings']['warmup']} warmup, {result['settings']['rounds']} round(s)). "
             f"Machine: {_machines(result)}."), ""]
    about = (result.get("run_config") or {}).get("description")
    if about and about != result["name"]:
        lines[1:1] = ["", f"Testing: {' '.join(about.split())[:500]}"]
    for notice in storageproxy.simulated_notices(result):
        lines += [f"> **{notice}**", ""]
    if not result.get("comparable", True):
        lines += [("> **Warning:** these results come from different machines or datasets; "
                  "timings are not comparable."), ""]
    lines += command_cluster.notes(result)
    if used := timeuse.text(result):
        lines += [used, ""]
    lines += [_plans_note(result), ""]
    lines += fairness_markdown(a.get("fairness_warnings") or [])
    lines += [("| configuration | target | total (common queries) | vs baseline (geomean) | CPU "
               "| CPU vs baseline (geomean) | Engine CPU (cgroup) | Engine CPU vs baseline | ok | errors | "
               "wrong results | validated |"),
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]

    def rel(c, g):
        return "baseline" if c["id"] == a["baseline"] else (f"{(g - 1) * 100:+.1f}%" if g else "–")

    def fmt_ecpu(v):
        return "not measured" if v is None else fmt_ms(v)

    for c in a["configs"]:
        t = a["totals"][c["id"]]
        ecpu_rel = rel(c, t.get("engine_cpu_geomean_ratio")) if t.get("total_engine_cpu_ms") is not None else "–"
        lines.append(f"| {_label(c)} | `{c['target_spec']}` | {fmt_ms(t['total_ms'])} | {rel(c, t['geomean_ratio'])} | "
                     f"{fmt_ms(t['total_cpu_ms'])} | {rel(c, t.get('cpu_geomean_ratio'))} | "
                     f"{fmt_ecpu(t.get('total_engine_cpu_ms'))} | {ecpu_rel} | {t['ok']} | {t['error']} | "
                     f"{t['wrong_result']} | {t['validated']} |")
    for c in a["failed_configs"]:
        lines.append(f"| {c['id']} | – | failed to start | | | | | | | | | |")
    lines.append("")
    if a.get("rounds"):
        has_order = any(r.get("order") for r in a["rounds"])
        header = ["round", *(["order"] if has_order else []), *(c["id"] for c in a["configs"])]
        lines += ["**Per-round results** (wall time over common queries):", "",
                  "| " + " | ".join(header) + " |",
                  "|---" * len(header) + "|"]
        for r in a["rounds"]:
            ord_col = [" → ".join(f"`{cid}`" for cid in r["order"])] if (has_order and r.get("order")) else (
                ["–"] if has_order else [])
            vals = []
            for c in a["configs"]:
                rc = r["configs"].get(c["id"]) or {}
                cell = fmt_ms(rc.get("wall_ms"))
                if rc.get("engine_cpu_ms") is not None:
                    cell += f" (cgroup CPU {fmt_ms(rc['engine_cpu_ms'])})"
                vals.append(cell)
            lines.append("| " + " | ".join([f"Round {r['round'] + 1}", *ord_col, *vals]) + " |")
        lines.append("")
    ecpu_notes = _engine_cpu_notes(a["configs"], a["totals"])
    if ecpu_notes:
        lines += ecpu_notes
    for c in a["configs"]:
        if c.get("overrides_not_applied"):
            lines += [(f"> **{c['id']}** runs on an existing cluster that keeps its own settings; not applied: "
                      f"`{json.dumps(c['overrides_not_applied'])}`"), ""]
        if c.get("benchmark_settings_not_applied"):
            lines += [(f"> **{c['id']}** runs without the benchmark's Trino settings: "
                       f"`{json.dumps(c['benchmark_settings_not_applied'])}`"), ""]
        translated = [q for q in result["queries"] if q["config_id"] == c["id"] and q.get("translated")]
        if translated:
            t = translated[0]["translated"]
            names = ", ".join(q["query"] for q in translated[:MAX_LISTED])
            more = len(translated) - MAX_LISTED
            lines += [(f"> **{c['id']}** ran {len(translated)} queries translated from the {t['from']} SQL to "
                       f"{t['to']} by {t['by']}: {names}{f' and {more} more' if more > 0 else ''}"), ""]
        if c.get("not_supported"):
            lines += [f"> **{c['id']}**: the engine {c['engine']} does not support {', '.join(c['not_supported'])}", ""]
    lines += [x for cid, text in engine_notes(a["configs"]) for x in (f"> **{cid}**: {text}", "")]
    features = feature_manifest.markdown(result.get("manifest"))
    if features:
        lines += [features]
    if a["changes"]:
        lines += [f"**Significant changes** (≥{SIGNIFICANT_CHANGE:.0%}, 95% CI excludes no change; negative = faster):", "",
                  "| query | configuration | change [95% CI] | plan changed |", "|---|---|---|---|"]
        shown = sorted(a["changes"], key=lambda c: -abs(c["ratio"] - 1))[:MAX_LISTED]
        for ch in sorted(shown, key=lambda c: c["ratio"]):
            lines.append(f"| {ch['query']} | {ch['config']} | {fmt_ratio(ch)} | {plan_changed(ch)} |")
        if len(a["changes"]) > MAX_LISTED:
            better = sum(1 for c in a["changes"] if c["ratio"] < 1)
            lines.append(f"\n{len(a['changes'])} significant changes in total ({better} faster, "
                         f"{len(a['changes']) - better} slower); the {MAX_LISTED} largest are listed, all are in the report.")
        lines.append("")
    else:
        lines += ["No significant per-query timing changes.", ""]
    if a.get("cpu_changes"):
        lines += [f"**Significant CPU time changes** (≥{SIGNIFICANT_CHANGE:.0%}, 95% CI excludes no change):", "",
                  "| query | configuration | CPU change [95% CI] | plan changed |", "|---|---|---|---|"]
        shown = sorted(a["cpu_changes"], key=lambda c: -abs(c["ratio"] - 1))[:MAX_LISTED]
        for ch in sorted(shown, key=lambda c: c["ratio"]):
            lines.append(f"| {ch['query']} | {ch['config']} | {fmt_ratio(ch)} | {plan_changed(ch)} |")
        if len(a["cpu_changes"]) > MAX_LISTED:
            lines.append(f"\n{len(a['cpu_changes'])} significant CPU time changes in total; the {MAX_LISTED} largest "
                         "are listed.")
        lines.append("")
    if a.get("engine_cpu_changes"):
        lines += [f"**Significant Engine CPU (cgroup) changes** (≥{SIGNIFICANT_CHANGE:.0%}, 95% CI excludes no change):", "",
                  "| query | configuration | Engine CPU change [95% CI] | plan changed |", "|---|---|---|---|"]
        shown = sorted(a["engine_cpu_changes"], key=lambda c: -abs(c["ratio"] - 1))[:MAX_LISTED]
        for ch in sorted(shown, key=lambda c: c["ratio"]):
            lines.append(f"| {ch['query']} | {ch['config']} | {fmt_ratio(ch)} | {plan_changed(ch)} |")
        if len(a["engine_cpu_changes"]) > MAX_LISTED:
            lines.append(f"\n{len(a['engine_cpu_changes'])} significant Engine CPU changes in total; the {MAX_LISTED} "
                         "largest are listed.")
        lines.append("")
    if a.get("input_changes"):
        lines += [f"**Bytes read from storage changed** (≥{INPUT_CHANGE:.0%}; pruning or pushdown changed):", "",
                  "| query | configuration | baseline | this configuration | change | plan changed |",
                  "|---|---|---|---|---|---|"]
        shown = sorted(a["input_changes"], key=lambda c: -abs(c["ratio"] - 1))[:MAX_LISTED]
        for ch in sorted(shown, key=lambda c: c["ratio"]):
            lines.append(f"| {ch['query']} | {ch['config']} | {fmt_bytes(ch['base_bytes'])} | {fmt_bytes(ch['bytes'])} | "
                         f"{(ch['ratio'] - 1) * 100:+.1f}% | {plan_changed(ch)} |")
        lines.append("")
    problems = [(r["query"], cid, c) for r in a["queries"] for cid, c in r["cells"].items()
                if c and c["status"] != "ok"]
    if problems:
        lines += ["**Failures:**", ""]
        lines += [f"- {q} on {cid}: {c['status']} {(c.get('error') or '')[:200]}" for q, cid, c in problems[:MAX_LISTED]]
        if len(problems) > MAX_LISTED:
            lines.append(f"- … {len(problems) - MAX_LISTED} more in the report")
        lines.append("")
    opa = {(q["config_id"], q["query"]): _median(q, "opa_requests") for q in result["queries"]}
    opa_configs = [c for c in a["configs"] if any(v is not None for (cid, _), v in opa.items() if cid == c["id"])]
    if opa_configs:
        lines += ["<details><summary>Requests to OPA per query (median)</summary>", "",
                  "| query | " + " | ".join(c["id"] for c in opa_configs) + " |",
                  "|---|" + "---|" * len(opa_configs)]
        for r in a["queries"]:
            vals = [opa.get((c["id"], r["query"])) for c in opa_configs]
            if any(v is not None for v in vals):
                lines.append(f"| {r['query']} | " + " | ".join("–" if v is None else f"{v:,.0f}" for v in vals) + " |")
        lines += ["", "</details>", ""]
    lines += _cold_markdown(cold_and_warm(result, a["configs"]),
                            _plans_timing(result) == "before" and any(q.get("plan") for q in result["queries"]))
    lines += storageproxy.markdown(result)
    lines += setting_sources_markdown(a.get("setting_sources") or [])
    differ = [r["query"] for r in a["queries"] if r["results_differ"]]
    if differ:
        lines += [f"**Result sets differ between configurations:** {', '.join(differ)}", ""]
        lines += [f"- {r['query']}, {html.escape(d[:300], quote=False)}" for r in a["queries"] for d in r.get("difference", [])]
        lines += [""] if lines[-1] else []
    if _several_engines(a):
        lines += [f"Results of different engines are compared cell by cell: {validate.ENGINE_RULES}.", ""]
    unknown = [f"{r['query']} ({html.escape(d, quote=False)})" for r in a["queries"] for d in r.get("not_compared", [])]
    if unknown:
        more = f"; and {len(unknown) - MAX_LISTED} more" if len(unknown) > MAX_LISTED else ""
        lines += [f"**Results of different engines not compared:** {'; '.join(unknown[:MAX_LISTED])}{more}", ""]
    if a["config_diff"]:
        lines += ["<details><summary>Settings that differ between configurations</summary>", "",
                  "| setting | " + " | ".join(c["id"] for c in a["configs"]) + " |",
                  "|---|" + "---|" * len(a["configs"])]
        for row in a["config_diff"][:60]:
            lines.append(f"| `{row['key']}` | " + " | ".join(
                html.escape(row["values"].get(c["id"]) or "–") for c in a["configs"]) + " |")
        lines += ["", "</details>", ""]
    lines.append(f"_{disclaimer(b['name'], b.get('disclaimer'))}_")
    return "\n".join(lines) + "\n"


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    env.filters.update(ms=fmt_ms, bytes=fmt_bytes, ratio=fmt_ratio)
    env.globals.update(label=_label)
    return env


def engine_notes(configs: list[dict]) -> list[tuple[str, str]]:
    """(configuration, text): what the engine says about itself, and that it ended during the run and was started
    again. And how a library engine was reached, which its times depend on."""
    out = []
    clients = {(c.get("effective_config") or {}).get("client") for c in configs}
    for c in configs:
        if (c.get("effective_config") or {}).get("client") == "network":
            out.append((c["id"], "the engine ran on a server of its own: its times include sending all rows to the harness"
                        + (", so they do not compare with those of the engines in this run that ran in a process of the "
                           "harness" if "in-process" in clients else "")))
        out += [(c["id"], f"the engine {note}") for note in (c.get("effective_config") or {}).get("notes") or []]
        why = (c.get("effective_config") or {}).get("restarts") or []
        if why:
            reasons = "; ".join(f"{w} ({n}x)" if (n := why.count(w)) > 1 else w for w in dict.fromkeys(why))
            times = "once" if len(why) == 1 else f"{len(why)} times"
            out.append((c["id"], f"the engine ended {times} during the run and started again with cold caches: {reasons}"))
    return out


def html_report(result: dict, a: dict, root: str | None = None, repo: str | None = None) -> str:
    data = payload(result, a)
    return _env().get_template("run.html").render(
        r=result, a=a, root=root, repo=repo, page="run", markdown=markdown(result, a),
        engine_notes=engine_notes(a["configs"]),
        data_json=json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/"))


# Metrics offered in the report's metric selector: key, label, kind (time|bytes|count).
METRICS = [
    ("wall_ms", "Wall time", "time"),
    ("total_cpu_ms", "CPU time", "time"),
    ("engine_cpu_ms", "Engine CPU (cgroup)", "time"),
    ("total_scheduled_ms", "Scheduled time", "time"),
    ("elapsed_ms", "Elapsed (engine)", "time"),
    ("planning_ms", "Planning time", "time"),
    ("analysis_ms", "Analysis time", "time"),
    ("execution_ms", "Execution time", "time"),
    ("queued_ms", "Queued time", "time"),
    ("total_blocked_ms", "Blocked time", "time"),
    ("physical_input_read_ms", "Input read time", "time"),
    ("physical_input_bytes", "Physical input", "bytes"),
    ("physical_input_positions", "Input rows", "count"),
    ("processed_input_bytes", "Processed input", "bytes"),
    ("processed_input_positions", "Processed rows", "count"),
    ("internal_network_input_bytes", "Exchange data", "bytes"),
    ("peak_user_memory_reservation_bytes", "Peak user memory", "bytes"),
    ("peak_total_memory_reservation_bytes", "Peak total memory", "bytes"),
    ("spilled_bytes", "Spilled", "bytes"),
    ("output_positions", "Output rows", "count"),
    ("total_drivers", "Drivers", "count"),
    # what pruning did (Iceberg scan metrics, recent Trino versions)
    ("scan_data_files", "Data files scanned", "count"),
    ("scan_data_file_bytes", "Data file bytes scanned", "bytes"),
    ("scan_data_manifests", "Manifests scanned", "count"),
    ("scan_skipped_data_manifests", "Manifests skipped", "count"),
    ("scan_bytes_read_storage", "Bytes read from storage", "bytes"),
    ("scan_bytes_read_cache", "Bytes read from cache", "bytes"),
    ("scan_parquet_selected_positions_pushdowns", "Parquet row-selection pushdowns", "count"),
    ("scan_positional_delete_files", "Positional delete files", "count"),
    ("scan_equality_delete_files", "Equality delete files", "count"),
    ("dynamic_filters", "Dynamic filters", "count"),
    ("opa_requests", "OPA requests", "count"),
    ("opa_memory_bytes", "OPA memory", "bytes"),
]
BOOTSTRAP_METRICS = {"wall_ms", "total_cpu_ms", "engine_cpu_ms", "total_scheduled_ms", "elapsed_ms"}


def payload(result: dict, a: dict) -> dict:
    """Everything the interactive report needs, as plain JSON."""
    configs = a["configs"]
    base = a["baseline"]
    by = {(q["config_id"], q["query"]): q for q in result["queries"]}
    present = {m for q in result["queries"] for m in (q.get("summary") or {})}
    metrics = [{"key": k, "label": lbl, "kind": kind} for k, lbl, kind in METRICS if k in present]
    queries = []
    try:
        descriptions = benchmarks.load(result["benchmark"]["name"]).descriptions()
    except ValueError:
        descriptions = dict((result.get("benchmark") or {}).get("descriptions") or {})
    for row in a["queries"]:
        qid = row["query"]
        cells = {}
        for c in configs:
            q = by.get((c["id"], qid))
            if not q:
                continue
            values = {}
            for m in metrics:
                s = (q.get("summary") or {}).get(m["key"])
                if s:
                    values[m["key"]] = {"median": s["median"], "min": s["min"], "max": s["max"],
                                        "cv": s.get("cv"), "runs": _measured(q, m["key"])}
            cell = row["cells"].get(c["id"]) or {}
            cells[c["id"]] = {
                "status": q["status"], "error": q.get("error"),
                "validation": (q.get("validation") or {}).get("status"),
                "validation_detail": (q.get("validation") or {}).get("detail"),
                "override": (q.get("override") or {}).get("reason"),
                **({"translated": f"from the {q['translated']['from']} SQL by {q['translated']['by']}"}
                   if q.get("translated") else {}),
                "plan_hash": query_plan_hash(q),
                "plan_changed": cell.get("plan_changed"),
                "rows": (q.get("result") or {}).get("rows"),
                "values": values,
            }
        sql = next((q.get("sql") for q in result["queries"] if q["query"] == qid and q.get("sql")), None)
        for cid, cell in cells.items():
            text = by[(cid, qid)].get("sql")
            if text is not None and text != sql:   # another engine: its override or translation ("": none)
                cell["sql"] = text
        queries.append({"q": qid, "cells": cells, "results_differ": row["results_differ"],
                        **{k: row[k] for k in ("difference", "not_compared") if k in row},
                        "ok_everywhere": row["ok_everywhere"], "sql": sql, "about": descriptions.get(qid)})
    plans = {}
    for q in result["queries"]:
        text = (q.get("plan") or {}).get("text")
        if text:
            plans.setdefault(q["query"], {})[q["config_id"]] = text
    common = [r["q"] for r in queries if r["ok_everywhere"]]
    totals = {}
    for c in configs:
        t = {}
        for m in metrics:
            vals = [r["cells"][c["id"]]["values"].get(m["key"], {}).get("median") for r in queries
                    if r["q"] in common and c["id"] in r["cells"]]
            if vals and all(v is not None for v in vals):
                t[m["key"]] = sum(vals)
        totals[c["id"]] = {"metrics": t, **{k: v for k, v in a["totals"][c["id"]].items()}}
    b = result["benchmark"]
    return {
        "meta": {"name": result["name"], "run_id": result["run_id"], "benchmark": b["title"],
                 "benchmark_id": b["name"], "scale_factor": b["scale_factor"], "layout": b["layout"],
                 "started_at": result["started_at"], "duration_seconds": result.get("duration_seconds"),
                 "machine": _machines(result), "fingerprint": result["machine"].get("fingerprint"),
                 "settings": result.get("settings"), "comparable": result.get("comparable", True),
                 "simulated": storageproxy.simulated_notices(result), "time_use": timeuse.text(result),
                 "no_plans": _no_plans(result),
                 "plans_timing": _plans_timing(result),
                 "plans_note": _plans_note(result),
                 "fairness_warnings": a.get("fairness_warnings") or [],
                 "description": (result.get("run_config") or {}).get("description"),
                 "request": (result.get("run_config") or {}).get("request"),
                 "kind": (result.get("run_config") or {}).get("kind", "manual"),
                 "profile": (result.get("run_config") or {}).get("profile")},
        "baseline": base,
        "manifest": result.get("manifest"),
        "configs": [{"id": c["id"], "target": c["target"], "variant": c["variant"], "version": c.get("version"),
                     "spec": c.get("target_spec"), "image": c.get("image"),
                     "commit": (c.get("source") or {}).get("commit"),
                     "pr": (c.get("source") or {}).get("pull_request"),
                     "variant_description": c.get("variant_description"),
                     "cpu_meter": c.get("cpu_meter")} for c in configs],
        "failed_configs": [{"id": c["id"], "error": c.get("start_error")} for c in a["failed_configs"]],
        "metrics": metrics,
        "queries": queries,
        "plans": plans,
        "common_queries": common,
        "totals": totals,
        "changes": a["changes"],
        "config_diff": a["config_diff"],
        "rounds": a.get("rounds") or [],
        "setting_sources": a.get("setting_sources") or [],
        "significant_change": SIGNIFICANT_CHANGE,
        **({"engine_rules": validate.ENGINE_RULES} if _several_engines(a) else {}),
    }


def write_report(result_paths: list[Path], out_html: Path | None = None, out_md: Path | None = None,
                 baseline: str | None = None) -> dict:
    from . import loadreport

    if any(loadreport.is_load(read_json(Path(p))) for p in result_paths):
        loadreport.write(result_paths, out_html, out_md)
        return {}
    result = load_results(result_paths)
    a = analyze(result, baseline)
    if out_html:
        out_html.parent.mkdir(parents=True, exist_ok=True)
        out_html.write_text(html_report(result, a))
    if out_md:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(markdown(result, a))
    return a
