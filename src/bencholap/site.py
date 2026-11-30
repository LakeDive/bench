"""JSON data builder for the LakeDive Bench web app (Cloudflare Pages).

    <results>/runs/<run_id>/result.json      written by `bencholap publish`

`bencholap data build --results <dir> --out <dir>` writes pure JSON (no HTML):

    data/index.json       site metadata, stats, schema version
    data/releases.json    official release time-series per benchmark x SF x layout x machine
    data/community.json   PR & branch improvements, ranked (PR + passing CI + verified + impact first)
    data/runs.json        every published run summary
    data/queries.json     flattened per-query comparisons for /explore
    runs/<run_id>/result.json   raw run JSON (copied for client-side detail & side-by-side compare)

Release history only combines runs from the same machine class (cluster profile and
hardware), benchmark, scale factor and layout, and only the default variant.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from . import report
from .util import read_json


def _runs(results_dir: Path) -> list[tuple[Path, dict]]:
    out = []
    for p in sorted((results_dir / "runs").glob("*/result.json")):
        try:
            out.append((p, read_json(p)))
        except (OSError, ValueError):
            continue
    out.sort(key=lambda x: x[1]["started_at"], reverse=True)
    return out


def _series(runs: list[tuple[Path, dict]]) -> list[dict]:
    groups: dict[tuple, dict[int, dict]] = defaultdict(dict)
    meta: dict[tuple, dict] = {}
    for _, r in sorted(runs, key=lambda x: x[1]["started_at"]):
        b = r["benchmark"]
        for c in r["configurations"]:
            if c.get("start_error") or c.get("variant") != "default":
                continue
            layout = c.get("layout") or b["layout"]
            key = (r["machine"]["fingerprint"], b["name"], b["scale_factor"], layout)
            meta[key] = {
                "machine": r["machine"]["display"],
                "fingerprint": r["machine"]["fingerprint"],
                "profile": r["machine"].get("profile"),
                "benchmark": b["title"],
                "benchmark_id": b["name"],
                "scale_factor": b["scale_factor"],
                "layout": layout,
            }
            if (c.get("source") or {}).get("kind") != "release" or c.get("version_number") is None:
                continue
            per_q = {}
            for q in r["queries"]:
                if q["config_id"] == c["id"] and q["status"] == "ok" and q["summary"].get("wall_ms"):
                    s = q["summary"]
                    per_q[q["query"]] = {
                        "wall": s["wall_ms"]["median"],
                        "cpu": (s.get("total_cpu_ms") or {}).get("median"),
                        "input": (s.get("physical_input_bytes") or {}).get("median"),
                        "mem": (s.get("peak_memory_bytes") or {}).get("median"),
                    }
            groups.setdefault(key, {})[c["version_number"]] = {
                "run_id": r["run_id"],
                "q": per_q,
                "started_at": r["started_at"],
            }
    series = []
    for key, points in groups.items():
        common = set.intersection(*(set(p["q"]) for p in points.values()))
        if not common:
            continue
        rows = []
        for v in sorted(points):
            p = points[v]
            cpus = [p["q"][q]["cpu"] for q in common]
            inputs = [p["q"][q]["input"] for q in common]
            mems = [p["q"][q]["mem"] for q in common]
            rows.append({
                "version": v,
                "run_id": p["run_id"],
                "started_at": p["started_at"],
                "total_ms": sum(p["q"][q]["wall"] for q in common),
                "cpu_ms": sum(cpus) if all(x is not None for x in cpus) else None,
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
    series.sort(key=lambda s: (s["benchmark"], float(s["scale_factor"]), s["layout"]))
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
            "peak_memory_bytes": t.get("peak_memory_bytes"),
            "physical_input_bytes": t.get("physical_input_bytes"),
            "geomean": t.get("geomean_ratio") if c["id"] != base else None,
            "failed": t.get("error", 0) + t.get("wrong_result", 0),
        })
    if len(cfgs) < 2:
        main = None
    else:  # sweeps: newest version vs oldest
        main = cfgs[-1] if rc.get("kind") == "sweep" else cfgs[1]
    base_cfg = cfgs[0] if cfgs else None
    ch = [x for x in a["changes"] if main and x["config"] == main["id"]]
    plan_changes = sum(1 for row in a["queries"] if main and (row["cells"].get(main["id"]) or {}).get("plan_changed"))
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
            or s["plan_changes"] > 0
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
            rows.append({
                "run_id": r["run_id"],
                "started_at": r["started_at"][:10],
                "kind": (r.get("run_config") or {}).get("kind", "manual"),
                "benchmark": r["benchmark"]["name"],
                "sf": r["benchmark"]["scale_factor"],
                "profile": r["machine"].get("profile"),
                "query": row["query"],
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
                "plan_changed": bool(cell.get("plan_changed")),
                "validation": cell.get("validation"),
            })
    return rows


def _compact_result(r: dict) -> dict:
    """Compact web-friendly result.json for Cloudflare Pages (< 25 MiB limit & fast browser loads).

    Preserves all run metadata, configuration summaries, feature manifest, and per-query
    summary metrics/status/validation/plan_hash; drops huge raw per-iteration arrays and
    repeated multi-MB plan texts (the full untouched result.json remains on the `results` branch).
    """
    seen_sql: set[str] = set()
    compact_queries = []
    for q in r.get("queries") or []:
        qid = q.get("query") or ""
        entry = {
            "config_id": q.get("config_id"),
            "query": qid,
            "status": q.get("status"),
            "validation": q.get("validation"),
            "plan_hash": q.get("plan_hash"),
            "error": q.get("error"),
            "summary": q.get("summary"),
        }
        if q.get("sql") and qid not in seen_sql:
            entry["sql"] = q["sql"]
            seen_sql.add(qid)
        compact_queries.append(entry)
    return {
        "run_id": r.get("run_id"),
        "name": r.get("name"),
        "started_at": r.get("started_at"),
        "duration_seconds": r.get("duration_seconds"),
        "benchmark": r.get("benchmark"),
        "machine": r.get("machine"),
        "configurations": r.get("configurations"),
        "run_config": r.get("run_config"),
        "queries": compact_queries,
    }


def build_data(results_dir: Path, out: Path, repo: str | None = None) -> Path:
    """Build pure JSON data files (no HTML) for the LakeDive web frontend."""
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or "LakeDive/bench"
    runs = _runs(results_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "data").mkdir(exist_ok=True)
    summaries, qrows = [], []
    for _path, r in runs:
        r = {**r, "comparable": True}
        a = report.analyze(r)
        run_dir = out / "runs" / r["run_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "result.json").write_text(json.dumps(_compact_result(r), separators=(",", ":")))
        summaries.append(_summary(r, a))
        qrows += _query_rows(r, a)
    series = _series(runs)
    community = _community_entries(summaries)
    verified_count = sum(1 for s in summaries if s["verified"])
    stats = {
        "runs": len(summaries),
        "verified": verified_count,
        "community": len(community),
        "community_prs": sum(1 for c in community if c["has_pr"]),
        "queries": len(qrows),
        "releases": len({p["version"] for s in series for p in s["points"]}),
    }
    (out / "data" / "runs.json").write_text(json.dumps(summaries, indent=2))
    (out / "data" / "releases.json").write_text(json.dumps(series, indent=2))
    (out / "data" / "series.json").write_text(json.dumps(series, indent=2))
    (out / "data" / "community.json").write_text(json.dumps(community, indent=2))
    (out / "data" / "queries.json").write_text(json.dumps(qrows))
    (out / "data" / "index.json").write_text(json.dumps({
        "schema_version": 2,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "repo": repo,
        "stats": stats,
        "endpoints": {
            "releases": "data/releases.json",
            "community": "data/community.json",
            "runs": "data/runs.json",
            "queries": "data/queries.json",
            "run_result_template": "runs/{run_id}/result.json",
        },
    }, indent=2))
    return out


def build(results_dir: Path, out: Path, repo: str | None = None) -> Path:
    """Alias for build_data (HTML rendering is now handled by the web/bench React app)."""
    return build_data(results_dir, out, repo)
