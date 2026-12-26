"""JSON data builder for the LakeDive Bench web app (Cloudflare Pages).

    <results>/runs/<run_id>/result.json.gz   written by `ldbench publish` (result.json for older runs)

`ldbench data build --results <dir> --out <dir>` writes pure JSON (no HTML):

    data/index.json       site metadata, stats, schema version
    data/releases.json    official release time-series per engine x benchmark x SF x layout x machine
    data/community.json   PR & branch improvements, ranked (PR + passing CI + verified + impact first)
    data/runs.json        every published run summary
    data/queries.json     flattened per-query comparisons for /explore
    runs/<run_id>/result.json   raw run JSON (copied for client-side detail & side-by-side compare)

Release history only combines runs of the same engine from the same machine class (cluster profile
and hardware), benchmark, scale factor and layout, and only the default variant without settings or access control.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import benchmarks, findings, profiles, queryprofile, replay, report, tags
from .plans import query_plan_hash
from .util import log, read_json, result_file, strip_generated_footer

_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_name(name: str) -> str:
    cleaned = _SAFE_SEGMENT.sub("_", str(name or "").strip()).strip(".")
    return cleaned or "unknown"


def _sf_sort_key(sf) -> tuple[int, float, str]:
    try:
        return (0, float(sf), str(sf))
    except (TypeError, ValueError):
        return (1, 0.0, str(sf))


def _is_load(r: dict) -> bool:
    """Load tests and replays: their measurements are levels of concurrent queries, not per-query repetitions."""
    return (r.get("run_config") or {}).get("kind") in ("load", "replay")


def _runs(results_dir: Path, subdir: str = "runs") -> list[tuple[Path, dict]]:
    out = []
    base = results_dir / subdir
    if not base.is_dir():
        return out
    for d in sorted(x for x in base.iterdir() if x.is_dir()):
        p = result_file(d)   # result.json.gz since publishing compresses it, result.json for older runs
        if not p:
            continue
        try:
            r = read_json(p)
        except (OSError, ValueError, EOFError):
            continue
        out.append((p, _normalize(r)))
    out.sort(key=lambda x: x[1].get("started_at") or "", reverse=True)
    return out


def _share_token(r: dict) -> str | None:
    token = r.get("share_token")
    return token if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9_-]{12,64}", token) else None


def served(results_dir: Path) -> set[str]:
    """Where build_data puts the runs of a results folder: runs/<run id>, and u/<token> for unlisted ones."""
    unlisted = {_share_token(r) for _, r in _runs(results_dir, "unlisted")} - {None}
    return {f"runs/{_safe_name(r['run_id'])}" for _, r in _runs(results_dir)} | {f"u/{t}" for t in unlisted}


def _current_title(name: str | None) -> str | None:
    """A benchmark's title as defined today, so runs published under an older name show the current one."""
    if not name:
        return None
    try:
        return benchmarks.load(name).title
    except (ValueError, KeyError, OSError):   # replay, uninstalled plugin and removed benchmarks: keep the run's title
        return None


def _normalize(r: dict) -> dict:
    """Display fixes for published runs: today's benchmark title, and no agent signature in the description."""
    b = r.get("benchmark")
    if isinstance(b, dict):
        title = _current_title(b.get("name"))
        if title and title != b.get("title"):
            r = {**r, "benchmark": {**b, "title": title}}
    rc = r.get("run_config")
    if isinstance(rc, dict) and rc.get("description"):
        desc = strip_generated_footer(rc["description"])
        if desc != rc["description"]:
            r = {**r, "run_config": {**rc, "description": desc}}
    return r


def _peak_mem(summary: dict | None) -> float | None:
    if not summary:
        return None
    for k in ("peak_total_memory_reservation_bytes", "peak_user_memory_reservation_bytes", "peak_memory_bytes"):
        v = (summary.get(k) or {}).get("median")
        if v is not None:
            return v
    return None


def _engine(c: dict) -> str:
    return c.get("engine") or "trino"   # results from before other engines existed do not say it


_SETTINGS = ("catalog", "config", "session", "jvm", "resource_groups", "cluster")


def _release(r: dict, c: dict) -> int | str | None:
    """The version that a configuration adds to the release history: Trino's number, or a text such as "2.0.1".
    None for other builds than official releases, for versions that are not only numbers, which have no order, and for
    releases that ran with access control or with settings of the target or of a variant that is called `default`. Not
    `overrides` in the configuration: they also have the settings that the benchmark needs."""
    if c.get("start_error") or c.get("variant") != "default" or c.get("access_control"):
        return None
    rc = r.get("run_config") or {}
    given = [t for t in rc.get("targets") or [] if isinstance(t, dict)
             and str(t.get("name") or t.get("source")) == c.get("target")]
    given += [v for v in rc.get("variants") or [] if isinstance(v, dict) and v.get("name") == "default"]
    if any(x.get(k) for x in given for k in _SETTINGS):
        return None
    version = c.get("version_number" if _engine(c) == "trino" else "version")
    official = (c.get("source") or {}).get("kind") in ("release", "pypi")
    return version if official and re.fullmatch(r"[0-9]+(\.[0-9]+)*", str(version)) else None


def _version_key(version: int | str) -> list[int]:
    return [int(n) for n in str(version).split(".")]


def _series(runs: list[tuple[Path, dict]]) -> list[dict]:
    groups: dict[tuple, dict[int | str, dict]] = defaultdict(dict)
    meta: dict[tuple, dict] = {}
    for _, r in sorted(runs, key=lambda x: x[1]["started_at"]):
        b = r["benchmark"]
        for c in r["configurations"]:
            version = _release(r, c)
            if version is None:
                continue
            layout = c.get("layout") or b["layout"]
            key = (_engine(c), r["machine"]["fingerprint"], b["name"], b["scale_factor"], layout)
            meta[key] = {
                "machine": r["machine"]["display"],
                "fingerprint": r["machine"]["fingerprint"],
                "profile": r["machine"].get("profile"),
                "benchmark": b["title"],
                "benchmark_id": b["name"],
                "scale_factor": b["scale_factor"],
                "layout": layout,
                "engine": _engine(c),
            }
            per_q = {}
            for q in r.get("queries") or []:
                s = q.get("summary") or {}
                wall_med = (s.get("wall_ms") or {}).get("median")
                if q.get("config_id") == c["id"] and q.get("status") == "ok" and wall_med is not None:
                    per_q[q["query"]] = {
                        "wall": wall_med,
                        "cpu": (s.get("total_cpu_ms") or {}).get("median"),
                        "engine_cpu": (s.get("engine_cpu_ms") or {}).get("median"),
                        "input": (s.get("physical_input_bytes") or {}).get("median"),
                        "mem": _peak_mem(s),
                    }
            groups.setdefault(key, {})[version] = {
                "run_id": r["run_id"],
                "config_id": c["id"],
                "q": per_q,
                "started_at": r["started_at"],
            }
    series = []
    for key, points in groups.items():
        common = set.intersection(*(set(p["q"]) for p in points.values()))
        if not common:
            continue
        rows = []
        for v in sorted(points, key=_version_key):
            p = points[v]
            cpus = [p["q"][q]["cpu"] for q in common]
            ecpus = [p["q"][q]["engine_cpu"] for q in common]
            inputs = [p["q"][q]["input"] for q in common]
            mems = [p["q"][q]["mem"] for q in common]
            rows.append({
                "version": v,
                "run_id": p["run_id"],
                "config_id": p["config_id"],
                "started_at": p["started_at"],
                "total_ms": sum(p["q"][q]["wall"] for q in common),
                "cpu_ms": sum(cpus) if all(x is not None for x in cpus) else None,
                "engine_cpu_ms": sum(ecpus) if all(x is not None for x in ecpus) else None,
                "input_bytes": sum(inputs) if all(x is not None for x in inputs) else None,
                "peak_memory_bytes": max(mems) if all(x is not None for x in mems) else None,
            })
        first = rows[0]["total_ms"] or None
        for row in rows:
            row["vs_first"] = (row["total_ms"] / first) if first else None
        series.append({
            **meta[key],
            "points": rows,
            "common_queries": len(common),
            "same_run": len({r["run_id"] for r in rows}) == 1,
        })
    series.sort(key=lambda s: (s["benchmark"], _sf_sort_key(s["scale_factor"]), s["layout"], s["engine"]))
    return series


def _extract_pr_info(r: dict, a: dict) -> dict | None:
    """Extract PR / branch metadata for non-release change targets."""
    rc = r.get("run_config") or {}
    manifest = rc.get("manifest") or {}
    m_targets = manifest.get("targets") or []
    # Check non-baseline configs or manifest entries for PR / branch targets
    change_entry = next((t for t in m_targets[1:] if t.get("pull_request") or (t.get("spec") or "").startswith(("github:", "https://github.com/", "pr:"))), None)
    change_cfg = next((c for c in a["configs"][1:] if (c.get("source") or {}).get("kind") in ("git", "pr", "github", "branch", "source")), None)
    spec = (change_entry or {}).get("spec") or (change_cfg or {}).get("target_spec") or ""
    is_community = bool(change_entry) or bool(change_cfg) or spec.startswith(("pr:", "github:", "https://github.com/"))
    if not is_community or rc.get("kind") in ("sweep", "release"):
        return None
    pr_ref = (change_entry or {}).get("pull_request")
    pr_url = (change_entry or {}).get("pr_url")
    if not pr_url and pr_ref and "#" in pr_ref:
        repo_part, num_part = pr_ref.split("#", 1)
        pr_url = f"https://github.com/{repo_part}/pull/{num_part}"
    return {
        "pull_request": pr_ref,
        "pr_url": pr_url,
        "pr_title": (change_entry or {}).get("pr_title"),
        "pr_state": (change_entry or {}).get("pr_state"),
        "pr_author": (change_entry or {}).get("pr_author") or (rc.get("request") or {}).get("requested_by"),
        "ci_status": (change_entry or {}).get("ci_status") or "unknown",
        "repo": (change_entry or {}).get("repo"),
        "branch": (change_entry or {}).get("label") or (change_entry or {}).get("ref"),
        "spec": spec,
        "commits_ahead": (change_entry or {}).get("ahead_by"),
    }


def _summary(r: dict, a: dict) -> dict:
    rc = r.get("run_config") or {}
    base = a.get("baseline")
    peak_mem_by_cfg: dict[str, float] = {}
    for q in r.get("queries") or []:
        if q.get("status") != "ok":
            continue
        pm = _peak_mem(q.get("summary"))
        if pm is not None:
            cid = q["config_id"]
            peak_mem_by_cfg[cid] = max(peak_mem_by_cfg.get(cid, 0.0), pm)
    cfgs = []
    for c in a["configs"]:
        t = a["totals"].get(c["id"], {})
        cfgs.append({
            "id": c["id"],
            "version": c.get("version"),
            "spec": c.get("target_spec"),
            "layout": c.get("layout"),
            "variant": c.get("variant"),
            "total_ms": t.get("total_ms"),
            "cpu_ms": t.get("total_cpu_ms"),
            "engine_cpu_ms": t.get("total_engine_cpu_ms"),
            "peak_memory_bytes": t.get("peak_memory_bytes") or peak_mem_by_cfg.get(c["id"]),
            "physical_input_bytes": t.get("physical_input_bytes") or t.get("total_input_bytes"),
            "geomean": t.get("geomean_ratio") if c["id"] != base else None,
            "failed": t.get("error", 0) + t.get("wrong_result", 0),
        })
    if len(cfgs) < 2:
        main = None
    else:  # sweeps: newest version vs oldest
        main = cfgs[-1] if rc.get("kind") == "sweep" else cfgs[1]
    base_cfg = cfgs[0] if cfgs else None
    ch = [x for x in a["changes"] if main and x["config"] == main["id"]]
    # None: no plans
    plan_changes = a["totals"].get((main or base_cfg or {}).get("id"), {}).get("plan_changes")
    total_failed = sum(c["failed"] for c in cfgs)
    any_start_err = any(c.get("start_error") for c in r.get("configurations") or [])
    q_count = len({q["query"] for q in r["queries"]})
    verified = (total_failed == 0 and not any_start_err and q_count > 0 and len(cfgs) > 0)

    def _ratio(a_val, b_val):
        return (b_val / a_val) if (a_val and b_val and a_val > 0) else None

    cpu_ratio = _ratio(base_cfg.get("cpu_ms") if base_cfg else None, main.get("cpu_ms") if main else None)
    input_ratio = _ratio(base_cfg.get("physical_input_bytes") if base_cfg else None,
                         main.get("physical_input_bytes") if main else None)
    mem_ratio = _ratio(base_cfg.get("peak_memory_bytes") if base_cfg else None,
                       main.get("peak_memory_bytes") if main else None)

    return {
        "run_id": r["run_id"],
        "name": r["name"],
        "description": rc.get("description"),
        "started_at": r["started_at"],
        "kind": rc.get("kind", "manual"),
        "profile": r["machine"].get("profile") or rc.get("profile"),
        "benchmark": r["benchmark"]["title"],
        "benchmark_id": r["benchmark"]["name"],
        "scale_factor": r["benchmark"]["scale_factor"],
        "layout": r["benchmark"]["layout"],
        "machine": r["machine"]["display"],
        "fingerprint": r["machine"]["fingerprint"],
        "queries": q_count,
        "baseline": base,
        "configs": cfgs,
        "geomean": main["geomean"] if main else None,
        "cpu_ratio": cpu_ratio,
        "input_ratio": input_ratio,
        "mem_ratio": mem_ratio,
        "improvements": sum(1 for x in ch if x["ratio"] < 1),
        "regressions": sum(1 for x in ch if x["ratio"] > 1),
        "plan_changes": plan_changes,
        "failed": total_failed,
        "verified": verified,
        "pr": _extract_pr_info(r, a),
        "issue": (rc.get("request") or {}).get("issue"),
        "requested_by": (rc.get("request") or {}).get("requested_by"),
        "duration_seconds": r.get("duration_seconds"),
    }


def _community_entries(summaries: list[dict]) -> list[dict]:
    """Build ranked list of community PR & branch runs (PR + passing CI + verified + impact first)."""
    items = []
    for s in summaries:
        pr = s.get("pr")
        if not pr:
            continue
        has_pr = bool(pr.get("pull_request"))
        ci_passed = pr.get("ci_status") == "passed"
        geomean = s.get("geomean")
        speedup_pct = ((1.0 - geomean) * 100.0) if geomean else 0.0
        cpu_saved_pct = ((1.0 - s["cpu_ratio"]) * 100.0) if s.get("cpu_ratio") else 0.0
        io_saved_pct = ((1.0 - s["input_ratio"]) * 100.0) if s.get("input_ratio") else 0.0
        interesting = (
            s["improvements"] > 0
            or (s["plan_changes"] or 0) > 0
            or abs(speedup_pct) >= 5.0
            or abs(cpu_saved_pct) >= 5.0
            or abs(io_saved_pct) >= 5.0
        )
        # Smart ranking: prefer linked PRs with passing tests, verified answers, and real/interesting gains
        score = 0.0
        if has_pr:
            score += 100.0
        if ci_passed:
            score += 40.0
        if s["verified"]:
            score += 30.0
        if interesting:
            score += 25.0
        score += max(min(speedup_pct, 50.0), -20.0)
        score += max(min(cpu_saved_pct * 0.5, 25.0), -10.0)
        score += max(min(io_saved_pct * 0.3, 15.0), -5.0)
        score += min(s["improvements"] * 2.0, 20.0)
        items.append({
            **s,
            "has_pr": has_pr,
            "ci_passed": ci_passed,
            "interesting": interesting,
            "rank_score": round(score, 2),
        })
    items.sort(key=lambda x: (x["rank_score"], x["started_at"]), reverse=True)
    return items


def _query_rows(r: dict, a: dict) -> list[dict]:
    """One row per query and non-baseline configuration, listed across runs (Explore, the MCP server's
    explore_query_changes). A run with a simulated storage delay is left out: only its own page can say what it is."""
    if (r.get("settings") or {}).get("storage"):
        return []
    rows = []
    base = a.get("baseline")
    bcfg = next((c for c in a["configs"] if c["id"] == base), None)
    for row in a["queries"]:
        b = row["cells"].get(base) or {}
        for c in a["configs"]:
            if c["id"] == base:
                continue
            cell = row["cells"].get(c["id"])
            if not cell:
                continue
            rr = cell.get("ratio") or {}
            cr = cell.get("cpu_ratio") or {}
            try:
                q_tags = list(tags.query_tags(r["benchmark"]["name"], row["query"]))
            except (ValueError, KeyError, OSError):
                q_tags = []
            rows.append({
                "run_id": r["run_id"],
                "started_at": (r.get("started_at") or "")[:10],
                "kind": (r.get("run_config") or {}).get("kind", "manual"),
                "benchmark": r["benchmark"]["name"],
                "sf": r["benchmark"]["scale_factor"],
                "profile": r["machine"].get("profile"),
                "query": row["query"],
                "tags": q_tags,
                "baseline": f"{base} ({bcfg.get('version')})" if bcfg else base,
                "target": f"{c['id']} ({c.get('version')})",
                "status": cell["status"],
                "base_ms": b.get("median_ms"),
                "ms": cell.get("median_ms"),
                "ratio": rr.get("ratio"),
                "low": rr.get("low"),
                "high": rr.get("high"),
                "significant": bool(rr.get("significant")),
                "cpu_ratio": cr.get("ratio"),
                "input_ratio": cell.get("input_ratio"),
                "plan_changed": cell.get("plan_changed"),
                "validation": cell.get("validation"),
                **({"engine": c["engine"]} if _engine(c) != "trino" else {}),   # as in results: without it Trino
            })
    return rows


def _measured_runs(q: dict, metric: str) -> list[float]:
    out = []
    for e in q.get("executions") or []:
        if e.get("warmup") or not e.get("ok"):
            continue
        v = e.get("wall_ms") if metric == "wall_ms" else (e.get("stats") or {}).get(metric)
        if isinstance(v, (int, float)):
            out.append(round(float(v), 2))
    return out


def _compact_result(r: dict, a: dict | None = None) -> dict:
    """Compact web-friendly result.json for Cloudflare Pages (< 25 MiB limit & fast browser loads).

    Preserves all run metadata, settings, datasets, config diffs, configuration summaries,
    feature manifest, and per-query summary metrics/status/validation/plan_hash plus compact
    measured run arrays for client-side 95% bootstrap CIs; moves multi-MB plan texts to
    lazy per-query files under `runs/<run_id>/plans/<query>.json`.
    """
    first_sql: dict[str, str] = {}
    compact_queries = []
    for q in r.get("queries") or []:
        qid = q.get("query") or ""
        raw_summary = q.get("summary") or {}
        summary = {}
        for mk, mv in raw_summary.items():
            if isinstance(mv, dict):
                item = dict(mv)
                if mk in report.BOOTSTRAP_METRICS:
                    runs = _measured_runs(q, mk)
                    if runs:
                        item["runs"] = runs
                summary[mk] = item
            else:
                summary[mk] = mv
        entry = {
            "config_id": q.get("config_id"),
            "query": qid,
            "status": q.get("status"),
            "validation": q.get("validation"),
            "plan_hash": query_plan_hash(q),
            "has_plan": bool((q.get("plan") or {}).get("text")),
            "error": q.get("error"),
            "summary": summary,
        }
        if q.get("sql") is not None and q["sql"] != first_sql.get(qid):   # once, and where another engine ran another text
            entry["sql"] = q["sql"]
            first_sql.setdefault(qid, q["sql"])
        if q.get("translated"):
            entry["translated"] = q["translated"]
        compact_queries.append(entry)
    return {
        "run_id": r.get("run_id"),
        "name": r.get("name"),
        "started_at": r.get("started_at"),
        "duration_seconds": r.get("duration_seconds"),
        **({"time_use": r["time_use"]} if r.get("time_use") else {}),
        "settings": r.get("settings"),
        "benchmark": r.get("benchmark"),
        "machine": r.get("machine"),
        "dataset": r.get("dataset"),
        "datasets": r.get("datasets"),
        "configurations": r.get("configurations"),
        "config_diff": (a or {}).get("config_diff") or [],
        "has_profile": bool(r.get("profile")),
        "visibility": r.get("visibility") or "public",
        "run_config": r.get("run_config"),
        "queries": compact_queries,
        **({"engine_results": found} if (found := {
            k: rows for k in ("difference", "not_compared")
            if (rows := {q["query"]: q[k] for q in (a or {}).get("queries") or [] if q.get(k)})}) else {}),
    }


def _write_profile_assets(src_run_dir: Path, r: dict, out_run_dir: Path) -> None:
    prof = r.get("profile")
    if not prof:
        return
    src_prof = src_run_dir / "profiles"
    prof = _write_query_profiles(src_prof, prof, out_run_dir / "profiles", r.get("storage_requests"))
    (out_run_dir / "profile.json").write_text(json.dumps(prof, separators=(",", ":")))
    if src_prof.is_dir():
        for html_file in src_prof.rglob("*.html"):
            rel = html_file.relative_to(src_prof)
            dst = out_run_dir / "profiles" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(html_file, dst)


def _write_query_profiles(src_prof: Path, prof: dict, out_prof: Path, counted: dict | None = None) -> dict:
    """Every query profile of the run as plain JSON, so that a page loads the one it shows. The files come out of runs of
    code nobody reviewed: only valid documents are copied, and the returned `profile` section names no others. It also
    gets the findings of each, computed here and not in the run, so that better rules reach old results.
    `counted`: the run's `storage_requests`; a profile gets those of its query."""
    prof = copy.deepcopy(prof)
    for config_id, config in prof.items() if isinstance(prof, dict) else ():
        index = config.get("query_profiles") if isinstance(config, dict) else None
        if not isinstance(index, dict) or not isinstance(index.get("queries"), dict):
            continue
        for qid, entry in index["queries"].items():
            if not isinstance(entry, dict) or "file" not in entry:
                continue
            try:
                src = (src_prof.parent / str(config.get("dir")) / str(entry["file"])).resolve()
                rel = src.relative_to(src_prof.resolve())   # ValueError: outside of the run
                if not rel.name.endswith(".json.gz"):       # never served as anything but JSON
                    raise ValueError(f"{rel} is not a .json.gz file")
                doc = _with_requests(queryprofile.read(src), counted, config_id, qid)
                data = json.dumps(doc, separators=(",", ":"))
                dst = out_prof / rel.with_suffix("")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(data)
            except (ValueError, OSError) as e:   # OSError also: the name of one file is the folder of another
                log.warning("query profile %s: %s", qid, e)
                index["queries"][qid] = {"error": "not a valid query profile"}
                continue
            index["queries"][qid] = {**entry, "file": str(entry["file"]).removesuffix(".gz"), "bytes": len(data),
                                     "findings": _findings(qid, doc)}
    return prof


def _with_requests(doc: dict, counted: Any, config_id: str, qid: str) -> dict:
    """The profile with the requests that the storage proxy counted for its statement; unchanged when it did not, or when
    what the run says about them is not valid. The sum of several statements is never shown as those of one."""
    try:
        of_query, statement = counted["configurations"][config_id]["queries"][qid], doc["statement"]
        if statement["count"] == 1:
            return queryprofile.add_storage(doc, of_query["storage"])
        if len(of_query["statements"]) != statement["count"]:
            return doc
        return queryprofile.add_storage(doc, of_query["statements"][statement["index"] - 1])
    except (KeyError, TypeError, IndexError):
        return doc
    except queryprofile.InvalidProfile as e:
        log.warning("storage requests of query %s: %s", qid, e)
        return doc


def _findings(qid: str, doc: dict) -> list[dict] | None:
    """Null: they could not be computed. A strange profile of an unreviewed run must never stop the whole site."""
    try:
        found = findings.findings(doc)
        json.dumps(found, allow_nan=False)
        return found
    except Exception as e:  # noqa: BLE001
        log.warning("findings of query profile %s: %r", qid, e)
        return None


def _write_lazy_plans(r: dict, run_dir: Path) -> None:
    plans_by_q: dict[str, dict[str, str]] = {}
    for q in r.get("queries") or []:
        text = (q.get("plan") or {}).get("text")
        if text and q.get("query") and q.get("config_id"):
            plans_by_q.setdefault(q["query"], {})[q["config_id"]] = text
    if not plans_by_q:
        return
    plans_dir = run_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    for qid, cfg_plans in plans_by_q.items():
        safe = _safe_name(qid)
        body = json.dumps(cfg_plans, separators=(",", ":"))
        if len(body.encode()) > MAX_PLAN_FILE_BYTES:
            per = MAX_PLAN_FILE_BYTES // (2 * len(cfg_plans))   # leave room for JSON escaping
            body = json.dumps({c: _trim_plan(t, per) for c, t in cfg_plans.items()}, separators=(",", ":"))
        (plans_dir / f"{safe}.json").write_text(body)


# Cloudflare Pages refuses files over 25 MiB (and then the whole deploy fails); a recursive CTE expanded in
# EXPLAIN can produce plan texts larger than that, which no one reads or diffs in a browser anyway.
MAX_PLAN_FILE_BYTES = 20 * 2**20


def _trim_plan(text: str, max_chars: int) -> str:
    """The start and end of a plan text too large for the site, with a line saying how much was left out."""
    if len(text) <= max_chars:
        return text
    head = text[: max_chars // 2].rsplit("\n", 1)[0]
    tail = text[-(max_chars // 2):].split("\n", 1)[-1]
    left_out = len(text) - len(head) - len(tail)
    return (f"{head}\n\n... {left_out:,} characters of this plan left out (the site keeps plan files under 20 MiB;"
            f" the full plan is in result.json.gz on the results branch) ...\n\n{tail}")


BENCHMARK_INTROS: dict[str, dict[str, str]] = {
    "tpch": {
        "short": "Wholesale supplier decision-support suite: 8 tables, 22 classic join/aggregation queries with official TPC validation answers.",
        "intro": (
            "TPC-H models a wholesale supplier with 8 tables (lineitem and orders are the large ones) and 22 "
            "ad-hoc decision-support queries covering joins, aggregations, and correlated subqueries. Data comes "
            "from tpcgen-cli (byte-identical to official dbgen; SF1 is ~1 GB / 6M lineitem rows). SF1 results are "
            "checked against the official validation answer set."
        ),
        "validation": "Official TPC-H validation answers (SF1)",
    },
    "tpcds": {
        "short": "Multi-channel retail analytics suite: 24 tables, 99 complex queries (CTEs, windows, ROLLUP, INTERSECT, subqueries).",
        "intro": (
            "TPC-DS models a retailer selling through stores, catalogs, and the web: 24 tables (7 fact tables "
            "such as store_sales and 17 dimensions) and 99 queries exercising complex multi-way joins, CTEs, "
            "window functions, ROLLUP, INTERSECT, and correlated subqueries. SF1 results are checked against "
            "the official qualification answer sets."
        ),
        "validation": "Official TPC-DS qualification answers (SF1)",
    },
    "clickbench": {
        "short": "Web-analytics wide table (105 columns) and 43 dashboard-style scan, GROUP BY, COUNT DISTINCT, and string-search queries.",
        "intro": (
            "ClickBench (by ClickHouse) is a single wide table of anonymized web-analytics events (hits, 105 columns) "
            "and 43 queries typical of dashboards and ad-hoc analytics: scans, COUNT DISTINCT, high-cardinality "
            "GROUP BY, string search, top-N, and date-range reports. SF N loads the first N million-row Parquet files "
            "(SF100 is the full dataset)."
        ),
        "validation": "Cross-configuration fingerprint check (no published answers)",
    },
    "ssb": {
        "short": "Star schema for dashboards: one fact table, four small dimensions, and 13 queries in four flights that filter more and more.",
        "intro": (
            "The Star Schema Benchmark (O'Neil, O'Neil, Chen, 2009) turns TPC-H into a star: the fact table lineorder "
            "(6 million rows at SF1) and the dimensions customer, supplier, part and date. Its 13 queries come in four "
            "flights that filter on one to four dimensions, and each query of a flight reads fewer rows. The data is "
            "derived from tpcgen-cli's TPC-H tables by the paper's rules, not written by the authors' generator: the "
            "table sizes and the share of rows each query reads follow the paper, but the rows differ from published "
            "SSB data."
        ),
        "validation": "Cross-configuration fingerprint check (no published answers)",
    },
    "hierarchy": {
        "short": "ldbench stress test for WITH RECURSIVE over 30-level trees combined with 15–22 joins, ROLLUP/CUBE, and CTE reuse.",
        "intro": (
            "A LakeDive Bench suite designed to stress recursive query planning and wide join optimization. It extends "
            "14 TPC-DS tables with three 30-level skewed trees (employees, product categories, geographic units). "
            "Its 20 queries walk trees top-down and bottom-up with WITH RECURSIVE (plus a 16-self-join baseline) "
            "combined with 15–22 joins of every kind, CTE reuse, ROLLUP/CUBE/GROUPING SETS, windows, and UNNEST."
        ),
        "validation": "Cross-configuration fingerprint check (generated data)",
    },
    "logistics": {
        "short": "ldbench OPA access-control benchmark: measures Trino overhead for row filters, column masks, and 1,000-table metadata checks.",
        "intro": (
            "A LakeDive Bench suite measuring what Open Policy Agent (OPA) row filters, column masks, and metadata "
            "authorization checks cost Trino itself (planning, optimization, execution). It models a maritime logistics "
            "domain with 30 operational tables, a security manifest, a 1,000-column wide_events table, and 1,000 empty "
            "tables for metadata discovery. Queries run both as the harness user and as policy-restricted users."
        ),
        "validation": "Cross-configuration fingerprint check (generated data)",
    },
}


def _recorded_benchmark_meta(name: str, runs: list[tuple[Path, dict]], sql_dir: Path | None) -> dict | None:
    """Fallback benchmark metadata for runs whose plugin package is not installed on the machine building the site."""
    matched = [r for _, r in runs if (r.get("benchmark") or {}).get("name") == name]
    if not matched:
        return None
    newest = matched[0]
    b = newest.get("benchmark") or {}
    title = str(b.get("title") or name)
    descs: dict[str, str] = {}
    qtags: dict[str, list[str]] = {}
    qsql: dict[str, str] = {}
    sfs: set[str] = set()
    layouts: list[str] = []
    layout_details: dict[str, dict] = {}
    tables: list[str] = list(b.get("tables") or [])
    qids: list[str] = []
    for r in reversed(matched):   # oldest -> newest so newer runs win on descriptions/tags/SQL
        rb = r.get("benchmark") or {}
        if rb.get("scale_factor") and rb.get("scale_factor") != "-":
            sfs.add(str(rb["scale_factor"]))
        for lay in rb.get("layouts") or ([rb["layout"]] if rb.get("layout") and rb.get("layout") != "-" else []):
            if lay not in layouts:
                layouts.append(lay)
                layout_details[lay] = {"description": "", "validated": False, "basis": ""}
        for k, v in (rb.get("descriptions") or {}).items():
            descs[str(k)] = str(v)
        for k, v in (rb.get("query_tags") or {}).items():
            if isinstance(v, list):
                qtags[str(k)] = [str(t) for t in v]
        for q in r.get("queries") or []:
            qid = q.get("query")
            if qid and qid not in qids:
                qids.append(qid)
            if qid and q.get("sql"):
                qsql[qid] = q["sql"]
        for qid in (r.get("load") or {}).get("queries") or []:
            if qid and qid not in qids:
                qids.append(qid)
        for qid in rb.get("descriptions") or ():
            if qid not in qids:
                qids.append(qid)
    if sql_dir is not None and qsql:
        bdir = sql_dir / _safe_name(name)
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "sql.json").write_text(json.dumps(qsql, separators=(",", ":")))
    qmap: dict[str, dict] = {}
    for qid in qids:
        entry: dict = {"tags": qtags.get(qid, [])}
        if descs.get(qid):
            entry["about"] = descs[qid]
        qmap[qid] = entry
    return {
        "title": title,
        "short": title,
        "intro": "",
        "validation": "",
        "disclaimer": str(b.get("disclaimer") or ""),
        "spec": b.get("spec"),
        "tables": tables,
        "scale_factors": sorted(sfs, key=_sf_sort_key),
        "layouts": layouts,
        "layout_details": layout_details,
        "subsets": [],
        "subset_details": {},
        "queries": qmap,
    }


def _build_meta(out: Path | None = None, runs: list[tuple[Path, dict]] | None = None) -> dict:
    """Export benchmark intros, query tags, descriptions, layouts, profiles, presets, and lazy SQL.

    Includes built-in benchmarks plus any benchmark that appears in `runs` (live definition if its plugin is
    installed, else the metadata recorded in the runs' result.json). Installed plugins with no runs are left out
    so a public site build on a machine with private plugins installed never lists them."""
    benches: dict[str, dict] = {}
    sql_dir = (out / "data" / "benchmarks") if out else None
    run_benches = {
        str((r.get("benchmark") or {}).get("name"))
        for _, r in (runs or ())
        if (r.get("benchmark") or {}).get("name") and (r.get("run_config") or {}).get("kind") != "replay"
    }
    for name in sorted(set(benchmarks.builtin()) | run_benches):
        try:
            b = benchmarks.load(name)
            descs = b.descriptions()
            sf0 = b.scale_factors()[0]
            qmap: dict[str, dict] = {}
            qsql: dict[str, str] = {}
            for qid in b.queries:
                try:
                    qtags = list(tags.query_tags(name, qid))
                except (ValueError, KeyError, OSError):
                    qtags = []
                entry: dict = {"tags": qtags}
                if descs.get(qid):
                    entry["about"] = descs[qid]
                qmap[qid] = entry
                if sql_dir is not None:
                    try:
                        qsql[qid] = b.query(qid, sf0).canonical_sql
                    except (ValueError, KeyError, OSError):
                        pass
            if sql_dir is not None and qsql:
                bdir = sql_dir / _safe_name(name)
                bdir.mkdir(parents=True, exist_ok=True)
                (bdir / "sql.json").write_text(json.dumps(qsql, separators=(",", ":")))

            info = BENCHMARK_INTROS.get(name, {})
            layout_details = {}
            for lname, lval in (b.layouts or {}).items():
                desc = lval.get("description") if isinstance(lval, dict) else getattr(lval, "description", "")
                val = lval.get("validated", False) if isinstance(lval, dict) else getattr(lval, "validated", False)
                basis = lval.get("basis") if isinstance(lval, dict) else getattr(lval, "basis", "")
                layout_details[lname] = {
                    "description": (desc or "").strip(),
                    "validated": bool(val),
                    "basis": (basis or "").strip(),
                }
            subset_details = {}
            for sname, sval in (b.subsets or {}).items():
                if isinstance(sval, dict):
                    subset_details[sname] = {
                        "description": (sval.get("description") or "").strip(),
                        "queries": list(sval.get("queries") or []),
                    }
                elif isinstance(sval, (list, tuple)):
                    subset_details[sname] = {"description": "", "queries": list(sval)}
                else:
                    subset_details[sname] = {
                        "description": (getattr(sval, "description", "") or "").strip(),
                        "queries": list(getattr(sval, "queries", []) or []),
                    }

            benches[name] = {
                "title": b.title,
                "short": info.get("short") or b.title,
                "intro": info.get("intro") or "",
                "validation": info.get("validation") or "",
                "disclaimer": b.disclaimer or "",
                "spec": b.spec,
                "tables": list(b.tables),
                "scale_factors": b.scale_factors(),
                "layouts": list((b.layouts or {}).keys()),
                "layout_details": layout_details,
                "subsets": list((b.subsets or {}).keys()),
                "subset_details": subset_details,
                "queries": qmap,
            }
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            if fallback := _recorded_benchmark_meta(name, runs or [], sql_dir):
                benches[name] = fallback
            continue
    prof_map: dict[str, dict] = {}
    for pname, p in profiles.clusters().items():
        if isinstance(p, dict):
            rp = p.get("replay") or {}
            prof_map[pname] = {
                "title": p.get("title") or pname,
                "description": p.get("description") or "",
                "status": p.get("status"),
                "scale_factors": p.get("scale_factors") or {},
                "cluster_type": (p.get("cluster") or {}).get("type", "docker"),
                "auto_approve": bool(p.get("auto_approve")),
                "max_targets": p.get("max_targets", 3),
                "access_control": p.get("access_control") or [],
                "load": p.get("load") or None,
                # what a replay request may choose on this profile (never the cluster's address or credentials)
                "replay": {"tables": rp.get("tables") or [], "identity": rp.get("identity") or
                           ["impersonate", "single-user"]} if rp else None,
            }
    preset_map: dict[str, dict] = {}
    for k, v in profiles.presets().items():
        if isinstance(v, dict):
            preset_map[k] = {
                "description": v.get("description") or "",
                "warmup": v.get("warmup"),
                "repetitions": v.get("repetitions"),
                "rounds": v.get("rounds"),
            }
    return {
        "tags": dict(tags.TAGS),
        "benchmarks": benches,
        "profiles": prof_map,
        "presets": preset_map,
        "load_presets": {k: {"title": v.get("title") or k, "users": v.get("users"), "duration": v.get("duration"),
                             "ramp": v.get("ramp"), "think_time": v.get("think_time")}
                         for k, v in profiles.load_presets().items()},
        "variants": {k: {"title": v.get("title") or k, "description": v.get("description") or "",
                         "variants": [x.get("name") for x in v.get("variants") or []]}
                     for k, v in profiles.variants().items()},
        "access_controls": {k: {"title": v.get("title") or k} for k, v in profiles.access_controls().items()},
        "replay_filters": sorted(replay.FILTERS) + ["min_wall_time"],
        "form_options": _form_options(),
    }


def _form_options() -> dict[str, list[str]]:
    """Option texts of the benchmark issue form's dropdowns by field id: a prefilled GitHub issue link must use the
    exact text (the site maps a chosen value to the option whose first word it is)."""
    form = Path(__file__).resolve().parents[2] / ".github" / "ISSUE_TEMPLATE" / "benchmark.yml"
    if not form.exists():
        return {}
    import yaml

    out = {}
    for b in yaml.safe_load(form.read_text()).get("body") or []:
        if b.get("type") == "dropdown" and b.get("id"):
            out[b["id"]] = [str(o) for o in (b.get("attributes") or {}).get("options") or []]
    return out


def _forge(run_workflow: str | None = None, request_form: bool = False, repo_url: str | None = None) -> dict:
    """Where requests are opened: provider (github | gitlab), repository URL and new-issue link for the site's
    request page (GitHub Actions and GitLab CI set these; LDBENCH_REPO_URL / LDBENCH_PROVIDER override).
    `run_workflow`: a private GitHub install, whose runs start from this workflow; with `request_form` also from an
    issue, at once when its author may start workflows. `repo_url`: this GitHub repository, whatever is set."""
    if not repo_url and (os.environ.get("CI_PROJECT_URL") or os.environ.get("LDBENCH_PROVIDER") == "gitlab"):
        url = os.environ.get("LDBENCH_REPO_URL") or os.environ.get("CI_PROJECT_URL") or ""
        return {"provider": "gitlab", "repo_url": url,
                "new_issue": f"{url}/-/issues/new?issuable_template=benchmark" if url else None}
    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    repo = os.environ.get("GITHUB_REPOSITORY") or "LakeDive/bench"
    url = repo_url or os.environ.get("LDBENCH_REPO_URL") or f"{server}/{repo}"
    if run_workflow and request_form:
        return {"provider": "github", "repo_url": url, "new_issue": f"{url}/issues/new?template=benchmark.yml",
                "writers_start": True}
    if run_workflow:
        return {"provider": "github", "repo_url": url, "new_issue": None,
                "run_workflow": f"{url}/actions/workflows/{run_workflow}"}
    return {"provider": "github", "repo_url": url, "new_issue": f"{url}/issues/new?template=benchmark.yml"}


def _write_query_histories(runs: list[tuple[Path, dict]], out: Path) -> None:
    """Write per-benchmark release history for every query: data/query-history/<benchmark>.json."""
    # bench -> query -> series_key -> version -> point
    by_bench: dict[str, dict[str, dict[tuple, dict[int | str, dict]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(dict)),
    )
    series_meta: dict[tuple, dict] = {}
    for _, r in sorted(runs, key=lambda x: x[1]["started_at"]):
        b = r["benchmark"]
        bname = b["name"]
        for c in r.get("configurations") or []:
            version = _release(r, c)
            if version is None:
                continue
            layout = c.get("layout") or b["layout"]
            skey = (_engine(c), r["machine"]["fingerprint"], bname, b["scale_factor"], layout)
            series_meta[skey] = {
                "machine": r["machine"]["display"],
                "fingerprint": r["machine"]["fingerprint"],
                "profile": r["machine"].get("profile"),
                "sf": b["scale_factor"],
                "layout": layout,
                "engine": _engine(c),
            }
            for q in r.get("queries") or []:
                if q.get("config_id") != c["id"] or q.get("status") != "ok":
                    continue
                s = q.get("summary") or {}
                wall = (s.get("wall_ms") or {}).get("median")
                if wall is None:
                    continue
                by_bench[bname][q["query"]][skey][version] = {
                    "version": version,
                    "run_id": r["run_id"],
                    "config_id": c["id"],
                    "started_at": r["started_at"],
                    "wall_ms": wall,
                    "cpu_ms": (s.get("total_cpu_ms") or {}).get("median"),
                    "engine_cpu_ms": (s.get("engine_cpu_ms") or {}).get("median"),
                    "input_bytes": (s.get("physical_input_bytes") or {}).get("median"),
                    "peak_memory_bytes": _peak_mem(s),
                    "plan_hash": query_plan_hash(q),
                }
    if not by_bench:
        return
    hdir = out / "data" / "query-history"
    hdir.mkdir(parents=True, exist_ok=True)
    for bname, qmap in by_bench.items():
        payload: dict[str, list[dict]] = {}
        for qid, smap in qmap.items():
            slist = []
            for skey, vmap in smap.items():
                pts = [vmap[v] for v in sorted(vmap, key=_version_key)]
                if pts:
                    slist.append({**series_meta[skey], "points": pts})
            slist.sort(key=lambda x: (_sf_sort_key(x["sf"]), x["layout"], x.get("profile") or "", x["engine"]))
            if slist:
                payload[qid] = slist
        (hdir / f"{_safe_name(bname)}.json").write_text(json.dumps(payload, separators=(",", ":")))


def build_data(results_dir: Path, out: Path, repo: str | None = None, run_workflow: str | None = None,
               request_form: bool = False, links: bool = True, repo_url: str | None = None) -> Path:
    """Build pure JSON data files (no HTML) for the LakeDive web frontend. Without `links` the site belongs to no
    repository: it links to none and offers no requests. `repo_url`: link to this one [default: from the environment]."""
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or "LakeDive/bench"
    all_runs = _runs(results_dir)
    runs = all_runs
    out.mkdir(parents=True, exist_ok=True)
    (out / "data").mkdir(exist_ok=True)
    summaries, qrows = [], []
    for path, r in runs:
        run_dir = out / "runs" / _safe_name(r["run_id"])
        if _is_load(r):
            summaries.append(_write_load_run(path, r, run_dir))
            continue
        r = {**r, "comparable": True}
        a = report.analyze(r)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "result.json").write_text(json.dumps(_compact_result(r, a), separators=(",", ":")))
        _write_lazy_plans(r, run_dir)
        _write_profile_assets(path.parent, r, run_dir)
        summaries.append(_summary(r, a))
        qrows += _query_rows(r, a)
    # Unlisted runs: written ONLY under u/<share_token>/, excluded from all public indexes.
    for path, r in _runs(results_dir, "unlisted"):
        token = _share_token(r)
        if not token:
            continue
        u_dir = out / "u" / token
        r = {**r, "comparable": True, "visibility": "unlisted"}
        if _is_load(r):
            _write_load_run(path, r, u_dir)
            continue
        a = report.analyze(r)
        u_dir.mkdir(parents=True, exist_ok=True)
        (u_dir / "result.json").write_text(json.dumps(_compact_result(r, a), separators=(",", ":")))
        _write_lazy_plans(r, u_dir)
        _write_profile_assets(path.parent, r, u_dir)
    runs = [(p, r) for p, r in runs if not _is_load(r)]   # release series and query histories: per-query runs
    series = _series(runs)
    community = _community_entries(summaries)
    _write_query_histories(runs, out)
    verified_count = sum(1 for s in summaries if s["verified"])
    stats = {
        "runs": len(summaries),
        "verified": verified_count,
        "community": len(community),
        "community_prs": sum(1 for c in community if c["has_pr"]),
        "queries": len(qrows),
        "releases": len({(s["engine"], p["version"]) for s in series for p in s["points"]}),
    }
    (out / "data" / "meta.json").write_text(json.dumps(_build_meta(out, all_runs), separators=(",", ":")))
    (out / "data" / "runs.json").write_text(json.dumps(summaries, indent=2))
    (out / "data" / "releases.json").write_text(json.dumps(series, indent=2))
    (out / "data" / "series.json").write_text(json.dumps(series, indent=2))
    (out / "data" / "community.json").write_text(json.dumps(community, indent=2))
    (out / "data" / "queries.json").write_text(json.dumps(qrows))
    q_by_bench: dict[str, list[dict]] = defaultdict(list)
    for row in qrows:
        q_by_bench[row["benchmark"]].append(row)
    if q_by_bench:
        qdir = out / "data" / "queries"
        qdir.mkdir(parents=True, exist_ok=True)
        for bname, brows in q_by_bench.items():
            (qdir / f"{_safe_name(bname)}.json").write_text(json.dumps(brows))
    (out / "data" / "index.json").write_text(json.dumps({
        "schema_version": 2,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "repo": repo if links else None,
        "forge": _forge(run_workflow, request_form, repo_url) if links else None,
        "stats": stats,
        "query_shards": sorted(q_by_bench.keys()),
        "endpoints": {
            "meta": "data/meta.json",
            "releases": "data/releases.json",
            "community": "data/community.json",
            "runs": "data/runs.json",
            "queries": "data/queries.json",
            "queries_shard_template": "data/queries/{benchmark}.json",
            "query_history_template": "data/query-history/{benchmark}.json",
            "run_result_template": "runs/{run_id}/result.json",
            # load tests and replays (kind load / replay in runs.json) also have these files
            "load_run_template": "runs/{run_id}/load.json",
            "load_events_template": "runs/{run_id}/events.csv",
        },
    }, indent=2))
    return out


MAX_PUBLISHED_EVENTS = 200_000   # events.csv of a published load run stays well below the 25 MiB page limit


def _write_load_run(path: Path, r: dict, run_dir: Path) -> dict:
    """runs/<id>/ (or u/<token>/) of a load test or replay: result.json (compact: everything but the raw events and
    telemetry, which are in the CSV files), load.json (what the run page shows), summary.md and the CSV downloads.
    Returns its entry of data/runs.json, the same index as every other run."""
    from .report import loadreport

    run_dir.mkdir(parents=True, exist_ok=True)
    loadreport.export([path], run_dir, max_events=MAX_PUBLISHED_EVENTS)
    slim = {k: v for k, v in r.items() if k not in ("sql_text",)}
    slim["load_results"] = {cid: {k: v for k, v in res.items() if k not in ("events", "telemetry")}
                            for cid, res in (r.get("load_results") or {}).items()}
    slim["queries"] = []
    slim["visibility"] = r.get("visibility") or "public"
    (run_dir / "result.json").write_text(json.dumps(slim, separators=(",", ":"), default=str))
    (run_dir / "summary.md").write_text(loadreport.markdown([r]))
    return _load_summary(r)


def _load_summary(r: dict) -> dict:
    rc = r.get("run_config") or {}
    ann = r.get("annotations") or {}
    b = r.get("benchmark") or {}
    configs, levels = [], []
    starts = {c["id"]: c for c in r.get("configurations") or []}
    for c in r.get("configurations") or []:
        res = (r.get("load_results") or {}).get(c["id"]) or {}
        configs.append({"id": c["id"], "version": c.get("version"), "engine": c.get("engine") or "trino",
                        "spec": c.get("target_spec"), "layout": c.get("layout"), "variant": c.get("variant"),
                        "failed": 1 if c.get("start_error") else 0})
        for sm in res.get("summary") or []:
            cl = sm.get("cluster") or {}
            levels.append({"config_id": c["id"], "level": sm["level"], "users": sm.get("users"),
                           "speed": sm.get("speed"), "multiplier": sm.get("multiplier"),
                           "executions": sm.get("executions"), "qps": sm.get("qps"),
                           "success_rate": sm.get("success_rate"),
                           "p50_ms": (sm.get("wall_ms") or {}).get("p50"), "p95_ms": (sm.get("wall_ms") or {}).get("p95"),
                           "queued_p95_ms": (sm.get("queued_ms") or {}).get("p95"),
                           "peak_running": cl.get("peak_running"), "peak_queued": cl.get("peak_queued"),
                           "peak_cpu": cl.get("peak_cpu_load"),
                           **{k: sm[k] for k in ("between_ms", "between_share", "disturbed", "refused",
                                                 "refused_share", "failed", "failed_share", "stopped_early",
                                                 "skipped_users") if k in sm}})
    groups = {g["group"] for res in (r.get("load_results") or {}).values() for g in res.get("groups") or []}
    failed = sum(c["failed"] for c in configs)
    rp = r.get("replay") or {}
    return {
        "run_id": r["run_id"], "name": r["name"], "description": rc.get("description") or ann.get("notes"),
        "started_at": r["started_at"], "kind": rc.get("kind"),
        "profile": (r.get("machine") or {}).get("profile") or rc.get("profile"),
        "benchmark": b.get("title") or "Replay", "benchmark_id": b.get("name") or "replay",
        "scale_factor": b.get("scale_factor") or "-", "layout": b.get("layout") or "-",
        "machine": (r.get("machine") or {}).get("display"), "fingerprint": (r.get("machine") or {}).get("fingerprint"),
        "queries": len(groups), "baseline": configs[0]["id"] if configs else None, "configs": configs,
        "geomean": None, "cpu_ratio": None, "input_ratio": None, "mem_ratio": None,
        "improvements": 0, "regressions": 0, "plan_changes": 0, "failed": failed,
        # a load run counts as complete when every configuration started and ran its levels
        "verified": bool(configs) and failed == 0 and all(
            any(lv["config_id"] == c for lv in levels) for c in starts),
        "pr": None, "issue": (rc.get("request") or {}).get("issue"),
        "requested_by": (rc.get("request") or {}).get("requested_by"),
        "duration_seconds": r.get("duration_seconds"),
        "workload_id": r.get("workload_id"), "labels": ann.get("labels") or [],
        "load": {"levels": levels, "users": (r.get("load") or {}).get("users"),
                 **({"replay": {"table": rp.get("table"), "from": rp.get("from"), "to": rp.get("to"),
                                "selected": rp.get("selected")}} if rp else {})},
    }


def build(results_dir: Path, out: Path, repo: str | None = None) -> Path:
    """Alias for build_data (HTML rendering is now handled by the web/bench React app)."""
    return build_data(results_dir, out, repo)
