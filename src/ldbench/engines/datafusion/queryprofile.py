"""DataFusion's operator metrics in the common query profile (ldbench/queryprofile.py).

One process runs the plan, so there is one stage and no workers. Times are those on a thread, summed over the
partitions; DataFusion does not measure CPU time or what an operator waits for."""

from __future__ import annotations

import re

STAGE = "0"
_KINDS = {"DataSource": "scan", "Filter": "filter_project", "Projection": "filter_project",
          "Aggregate": "aggregation", "Sort": "sort", "WindowAgg": "window", "BoundedWindowAgg": "window",
          "GlobalLimit": "limit", "LocalLimit": "limit", "Repartition": "local_exchange",
          "CoalescePartitions": "local_exchange", "SortPreservingMerge": "local_exchange"}
_JOIN_TYPES = {"Inner": "inner", "Left": "left", "Right": "right", "Full": "full",
               "LeftSemi": "semi", "RightSemi": "semi"}
_DISTRIBUTIONS = {"Partitioned": "partitioned", "CollectLeft": "broadcast"}
# Where an operator writes its keys. Only plain columns are taken, `name@position`.
_KEYS = {"join": r"\bon=\[(.*?)\](?:,|$)", "aggregation": r"\bgby=\[(.*?)\](?:,|$)",
         "sort": r"\bexpr=\[(.*?)\](?:,|$)", "top_n": r"\bexpr=\[(.*?)\](?:,|$)",
         "local_exchange": r"\bHash\(\[(.*?)\], \d+\)"}
_COLUMN = re.compile(r"\(?([A-Za-z_][A-Za-z0-9_]*)@\d+\)?(?: as \w+| (?:ASC|DESC).*)?")
# nanoseconds; none is part of another
_TIMES = ("elapsed_compute", "time_elapsed_processing", "repartition_time")


def query_profile(answer: dict, tables: dict[str, str], version: str) -> dict:
    """What finish() makes the document of. `answer`: of the worker's profile(); `tables`: directory in the
    bucket -> name of the table."""
    operators: list[dict] = []
    _operators(answer["plan"], None, tables, operators)
    stats, wall = answer["stats"], answer["wall_ms"]
    analysis, planning = stats["analysis_ms"], stats["planning_ms"]
    io = _io(stats.get("physical_input_bytes"))
    return {
        "engine": {"version": version}, "wall_ms": wall,
        "phases_ms": {"analysis": analysis, "planning": planning,
                      "running": max(0.0, wall - analysis - planning)},
        "rows_out": answer["row_count"], "spilled_bytes": stats.get("spilled_bytes"), "io": io,
        "stages": [{"id": STAGE, "inputs": [], "tasks": 1, "rows_out": answer["row_count"],
                    "time": {"scheduled_ms": sum(o["time"]["scheduled_ms"] or 0 for o in operators)},
                    "input_bytes": io["input_bytes"], "spilled_bytes": stats.get("spilled_bytes")}],
        "operators": operators,
    }


def _io(read: int | None) -> dict:
    return {"input_bytes": read, "storage_bytes": read}   # there is no cache of data


def _operators(node: dict, parent: str | None, tables: dict[str, str], out: list[dict]) -> int | None:
    """Adds the operator and those below it; returns its rows."""
    text, metrics = " ".join(node["text"].split()), node["metrics"]
    name = re.match(r"\w*", text)[0]
    short = name.removesuffix("Exec")
    kind = ("join" if short.endswith("Join") else "top_n" if "SortExec: TopK(" in text
            else _KINDS.get(short, "other"))
    times = [metrics[t] for t in _TIMES if t in metrics]
    operator = {
        "id": str(len(out)), "stage": STAGE, "parent": parent, "name": name, "kind": kind,
        "units": node["partitions"],
        "time": {"scheduled_ms": sum(times) / 1e6 if times else None},
        "rows_out": metrics.get("output_rows"), "bytes_out": metrics.get("output_bytes"),
        "spilled_bytes": metrics.get("spilled_bytes"),
        "join": _join(short, text) if kind == "join" else None, "keys": _keys(kind, text),
        "scan": {"table": next((t for d, t in tables.items() if d in text), None),
                 "io": _io(metrics.get("bytes_scanned"))} if kind == "scan" else None,
    }
    out.append(operator)
    rows = [_operators(n, operator["id"], tables, out) for n in node["inputs"]]
    operator["rows_in"] = sum(rows) if rows and None not in rows else None
    return operator["rows_out"]


def _join(name: str, text: str) -> dict:
    kind, mode = re.search(r"\bjoin_type=(\w+)", text), re.search(r"\bmode=(\w+)", text)
    return {"type": "cross" if name == "CrossJoin" else _JOIN_TYPES.get(kind[1], "other") if kind else None,
            "distribution": _DISTRIBUTIONS.get(mode[1]) if mode else None}


def _keys(kind: str, text: str) -> list[str] | None:
    found = re.search(_KEYS[kind], text) if kind in _KEYS else None
    names = [m[1] for part in found[1].split(", ") if (m := _COLUMN.fullmatch(part))] if found else []
    return list(dict.fromkeys(names)) or None
