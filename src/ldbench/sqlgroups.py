"""SQL groups: statements that differ only in literal values belong to one group.

`template(sql)` parses the statement with sqlglot (Trino dialect), replaces every literal with `?` and collapses
`IN (...)` lists to `IN (?)`; statements sqlglot cannot parse fall back to a regex normalization. The hash of the
template is the `group_id`. Templates hold no literal values, so they can be stored where full SQL text cannot
(`store_sql: hash`).

`aggregate(events)` ranks the groups of a load or replay run by what they cost: count, total and p95 wall time,
total CPU, peak memory, input bytes, spill, errors and share of all CPU.
"""

from __future__ import annotations

import hashlib
import logging
import re
from functools import lru_cache
from typing import Any

import sqlglot
from sqlglot import exp

from . import stats

_STRING = re.compile(r"'(?:[^']|'')*'")
_NUMBER = re.compile(r"(?<![A-Za-z_0-9.])-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\b")
_IN_LIST = re.compile(r"\bin\s*\(\s*\?(?:\s*,\s*\?)+\s*\)", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
MAX_PARSE = 200_000   # longer statements are normalized with regexes only
logging.getLogger("sqlglot").setLevel(logging.ERROR)   # "falling back to parsing as a Command" for SHOW ...


def _regex_template(sql: str) -> str:
    s = _STRING.sub("?", sql)
    s = _NUMBER.sub("?", s)
    s = _SPACE.sub(" ", s).strip().rstrip(";").lower()
    return _IN_LIST.sub("in (?)", s)


@lru_cache(maxsize=20_000)
def template(sql: str) -> str:
    if len(sql) > MAX_PARSE:
        return _regex_template(sql)
    try:
        tree = sqlglot.parse_one(sql, read="trino")
    except Exception:  # noqa: BLE001 - any parse problem: regex fallback
        return _regex_template(sql)
    if tree is None or isinstance(tree, exp.Command):   # SHOW ..., statements sqlglot keeps as text
        return _regex_template(sql)

    def strip(node: exp.Expression) -> exp.Expression:
        if isinstance(node, exp.In) and node.expressions and all(isinstance(e, exp.Literal) for e in node.expressions):
            node.set("expressions", [exp.Placeholder()])
            return node
        if isinstance(node, exp.Literal):
            return exp.Placeholder()
        return node

    try:
        return _SPACE.sub(" ", tree.transform(strip).sql(dialect="trino", normalize=True, comments=False)).strip()
    except Exception:  # noqa: BLE001
        return _regex_template(sql)


def group_id(sql: str) -> str:
    return hashlib.sha256(template(sql).encode()).hexdigest()[:12]


def sorted_by_cpu(groups: list[dict]) -> bool:
    """Whether aggregate() sorts these groups by CPU. A group whose queries all failed has none and says nothing."""
    return all("cpu_ms" in g for g in groups if g["errors"] < g["count"]) and any("cpu_ms" in g for g in groups)


def aggregate(events: list[dict], key: str = "group", templates: dict[str, str] | None = None,
              top: int | None = None) -> list[dict]:
    """Per-group cost of executed events (fields wall_ms, cpu_ms, peak_mem, input_bytes, spilled, status). A total that
    no event of the group reports is absent. Sorted by total CPU when every group with a successful query has it, else
    by total wall time. With `orig_*` fields (replay), the same totals of the original executions are added."""
    groups: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.get("status") == "skipped":
            continue
        g = groups.setdefault(e.get(key) or "?", {"group": e.get(key) or "?", "count": 0, "errors": 0, "rejected": 0,
                                                   "walls": [], "_counts": {},
                                                   "orig_wall_ms": 0.0, "orig_cpu_ms": 0.0, "orig_count": 0})
        g["count"] += 1
        if e.get("status") != "ok":
            g["errors"] += 1
            if e.get("status") == "rejected":
                g["rejected"] += 1
        if isinstance(e.get("wall_ms"), (int, float)):
            g["walls"].append(e["wall_ms"])
        for f in ("cpu_ms", "input_bytes", "spilled", "queued_ms"):
            if isinstance(e.get(f), (int, float)):
                g[f] = g.get(f, 0.0) + e[f]
                g["_counts"][f] = g["_counts"].get(f, 0) + 1
        if isinstance(e.get("peak_mem"), (int, float)):
            g["peak_mem"] = max(g.get("peak_mem", 0.0), e["peak_mem"])
        if isinstance(e.get("orig_wall_ms"), (int, float)):
            g["orig_wall_ms"] += e["orig_wall_ms"]
            g["orig_count"] += 1
        if isinstance(e.get("orig_cpu_ms"), (int, float)):
            g["orig_cpu_ms"] += e["orig_cpu_ms"]
    total_cpu = sum(g.get("cpu_ms", 0.0) for g in groups.values()) or 1.0
    total_orig_cpu = sum(g["orig_cpu_ms"] for g in groups.values()) or 1.0
    out = []
    for g in groups.values():
        counts = g.pop("_counts")
        if not g["rejected"]:
            g.pop("rejected")
        partial = {f: {"covered": c, "total": g["count"]} for f, c in counts.items() if 0 < c < g["count"]}
        if partial:
            g["partial_totals"] = partial
        walls = sorted(g.pop("walls"))
        g["wall_ms_total"] = round(sum(walls), 1)
        g["wall_ms_p50"] = stats.percentile(walls, 50)
        g["wall_ms_p95"] = stats.percentile(walls, 95)
        if "cpu_ms" in g:
            g["cpu_share"] = round(g["cpu_ms"] / total_cpu, 4)
        if g["orig_count"]:
            g["orig_cpu_share"] = round(g["orig_cpu_ms"] / total_orig_cpu, 4)
        else:
            for k in ("orig_wall_ms", "orig_cpu_ms", "orig_count"):
                g.pop(k)
        if templates and g["group"] in templates:
            g["template"] = templates[g["group"]][:2000]
        out.append({k: (round(v, 1) if isinstance(v, float) and k not in ("cpu_share", "orig_cpu_share") else v)
                    for k, v in g.items()})
    out.sort(key=lambda g: -g["wall_ms_total"])
    if sorted_by_cpu(out):
        out.sort(key=lambda g: -g.get("cpu_ms", 0.0))
    return out[:top] if top else out
