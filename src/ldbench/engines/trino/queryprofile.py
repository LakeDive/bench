"""Trino's query info (`/v1/query/{id}`) as a common query profile (ldbench/queryprofile.py).

Field names and meanings were checked with real answers of Trino 405, 470, 480 and 484. What is taken, how it is
computed, and what is left out because results are published: docs/query-profile.md.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from itertools import pairwise
from statistics import median
from typing import Any

from ...queryprofile import sum_times, total
from . import _duration_ms as _ms
from . import _size_bytes

# Unit of work: a driver. Operator type (without "Operator") -> kind. Everything else is `other`.
_KINDS = {
    "scan": ("TableScan", "ScanFilterAndProject", "IndexSource"),
    "filter_project": ("FilterAndProject",),
    "join": ("LookupJoin", "HashSemiJoin", "NestedLoopJoin", "SpatialJoin", "LookupOuter", "IndexJoin"),
    "join_build": ("HashBuilder", "SetBuilder", "NestedLoopBuild", "SpatialIndexBuilder", "IndexBuild"),
    "aggregation": ("HashAggregation", "Aggregation", "StreamingAggregation", "DistinctLimit", "MarkDistinct"),
    "sort": ("OrderBy",),
    "top_n": ("TopN", "TopNRanking"),
    "window": ("Window", "RowNumber", "PatternRecognition"),
    "limit": ("Limit",),
    "exchange_receive": ("Exchange", "Merge"),
    "exchange_send": ("PartitionedOutput", "TaskOutput"),
    "local_exchange": ("LocalExchangeSource", "LocalExchangeSink", "LocalMergeSource"),
    "write": ("TableWriter", "TableFinish", "MergeWriter", "MergeProcessor", "RefreshMaterializedView", "TableExecute",
              "SimpleTableExecute", "TableMutation"),
}
_KIND = {name: kind for kind, names in _KINDS.items() for name in names}
_BLOCKED_ON = {"scan": "scan_input", "exchange_receive": "exchange", "exchange_send": "output", "output": "output",
               "join": "join_build", "LocalExchangeSource": "local_exchange", "LocalExchangeSink": "local_exchange",
               "LocalMergeSource": "local_exchange"}
_JOIN_TYPES = {"InnerJoin": "inner", "LeftJoin": "left", "RightJoin": "right", "FullJoin": "full", "SemiJoin": "semi",
               "CrossJoin": "cross"}
_OTHER_END = {"LocalExchangeSink": ("LocalExchangeSource", "LocalMergeSource"), "HashBuilder": ("LookupJoin",),
              "SetBuilder": ("HashSemiJoin",), "NestedLoopBuild": ("NestedLoopJoin",),
              "SpatialIndexBuilder": ("SpatialJoin",)}
_DISTRIBUTIONS = {"PARTITIONED": "partitioned", "REPLICATED": "broadcast"}
# The first version whose file system caches all report what they read and loaded in the scan's metrics.
CACHE_METRICS_SINCE = 484
MAX_BUCKETS = 240
_NAME = r"[A-Za-z_][A-Za-z0-9_$]*"
_COLUMN = rf'(?:{_NAME}|"{_NAME}")'   # old versions quote the columns of a plan


# ---------------------------------------------------------------- values
def _bytes(v: Any) -> int | None:
    size = _size_bytes(v)
    return None if size is None else round(size)


def _count(v: Any) -> int | None:
    return round(v) if isinstance(v, (int, float)) and math.isfinite(v) else None   # "NaN" is a string


def _nanos(distribution: Any) -> float | None:
    """Total of a DistributionSnapshot in nanoseconds."""
    value = distribution.get("total") if isinstance(distribution, dict) else None
    return value / 1e6 if isinstance(value, (int, float)) else None


def _metric(metrics: Any, name: str) -> Any:
    m = (metrics or {}).get(name)
    return (m.get("total", m.get("duration")) if isinstance(m, dict) else None)


def _epoch(v: Any) -> float | None:
    """ISO time with up to nanoseconds -> seconds since 1970."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", str(v))
    return datetime.fromisoformat(m.group(1) + "+00:00").timestamp() + float(m.group(2) or 0) if m else None


def _since(v: Any, start: float | None) -> float | None:
    """Milliseconds after `start`; workers have their own clocks, so never less than 0."""
    at = _epoch(v)
    return None if at is None or start is None else max(0.0, (at - start) * 1000)


def _sum(values) -> float | None:
    """Sum of the values that are reported; None when none is."""
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _names(text: Any) -> list[str]:
    """Column names of a plan's `[a, b DESC, c::bigint]`; anything that is not a plain name is left out."""
    text = re.sub(r"'(?:[^']|'')*'", "?", str(text or "").strip("[]"))   # a constant can look like a list of names
    text = re.sub(rf'"(?!{_NAME}")(?:[^"]|"")*"', "?", text)
    while text != (shorter := re.sub(r"\([^()]*\)", "?", text)):
        text = shorter
    if re.search(r"['()]", text):   # cut off in the middle: no telling what is inside of it
        return []
    parts = text.split(", ")
    return [m.group(1).strip('"') for p in parts if (m := re.match(rf"({_COLUMN})(?=$| |::)", p))]


# ---------------------------------------------------------------- the profile
def query_profile(info: dict, wall_ms: float, version: str | None) -> dict:
    """What finish() makes the document of. `info`: the final query info; `wall_ms`: measured by the client; `version`:
    of the cluster."""
    qs = info.get("queryStats") or {}
    created = _epoch(qs.get("createTime"))
    cache_known = _cache_known(version)

    raw_stages = _stages(info)
    nodes = sorted({_node(t) for s in raw_stages for t in s.get("tasks") or []})
    workers = {n: f"w{i}" for i, n in enumerate(nodes, 1)}
    stages = [_stage(s, workers, created) for s in raw_stages]
    ran_on = {s["id"]: {t["worker"] for t in s["task_list"]} for s in stages}
    operators, exchanges, series = [], [], []
    for i, s in enumerate(raw_stages):
        plan = _Plan(s, info.get("inputs") or [])
        operators += _operators(s, plan, workers, cache_known, root=i == 0)
        exchanges += _exchanges(s, plan, workers, ran_on)
        series.append((_id(s), _series(s)))
    scans = [o["scan"]["io"] for o in operators if o["scan"]]
    elapsed = _ms(qs.get("elapsedTime"))
    return {
        "engine": {"version": version},
        "query_id": info.get("queryId"),
        "wall_ms": wall_ms,
        "engine_ms": elapsed,
        "phases_ms": _phases(qs, elapsed, writes=info.get("updateType") is not None),
        "planning": {"cpu_ms": _ms(qs.get("planningCpuTime")), "steps": _steps(qs)},
        "rows_out": _count(qs.get("outputPositions")),
        "memory": {"peak_user_bytes": _bytes(qs.get("peakUserMemoryReservation")),
                   "peak_total_bytes": _bytes(qs.get("peakTotalMemoryReservation"))},
        "spilled_bytes": _sum(s["spilled_bytes"] for s in stages) if stages else _bytes(qs.get("spilledDataSize")),
        "io": {
            "input_bytes": _bytes(qs.get("physicalInputDataSize")),
            "input_rows": _count(qs.get("physicalInputPositions")),
            "read_ms": _ms(qs.get("physicalInputReadTime")),
            **{k: total(s[k] for s in scans) if scans else (0 if cache_known else None)
               for k in ("cache_read_bytes", "cache_loaded_bytes", "storage_bytes")},
            "written_bytes": _bytes(qs.get("physicalWrittenDataSize")),
            "written_rows": _count(qs.get("writtenPositions")),
        },
        "workers": [{
            "id": w, "tasks": len(tasks), "time": sum_times([t["time"] for t in tasks]),
            "input_bytes": total(t["input_bytes"] for t in tasks),
            "exchange_bytes_in": total(t["exchange_bytes_in"] for t in tasks),
        } for w in workers.values() if (tasks := [t for s in stages for t in s["task_list"] if t["worker"] == w])],
        "stages": stages,
        "operators": operators,
        "exchanges": exchanges,
        "timeline": _timeline(series, created),
        "extra": {"trino": _extra(qs)},
    }


def _phases(qs: dict, elapsed: float | None, writes: bool) -> dict:
    """Trino's query states follow each other: queued, waiting for resources, dispatching, planning, starting,
    running, finishing. The analysis is not a state: it runs while the query is still queued, waiting or being
    dispatched, so it is taken out of those three. `running` is the rest of the elapsed time.

    A query is finishing until its transaction is committed and the client has fetched the last row. Trino has one
    number for both: a SELECT has nothing to commit, and a statement that changes something returns one row."""
    analysis, planning = _ms(qs.get("analysisTime")), _ms(qs.get("planningTime"))
    starting, finishing = _ms(qs.get("startingTime")), _ms(qs.get("finishingTime"))
    before = total(_ms(qs.get(k)) for k in ("queuedTime", "resourceWaitingTime", "dispatchingTime"))
    queued = None if before is None else max(0.0, before - (analysis or 0))
    known = [before, planning, finishing]
    running = None if elapsed is None or None in known else max(0.0, elapsed - sum(known) - (starting or 0))
    return {"queued": queued, "analysis": analysis, "planning": planning, "starting": starting, "running": running,
            "finishing": finishing if writes else None, "result": None if writes else finishing}


def _steps(qs: dict) -> list[dict] | None:
    rules = qs.get("optimizerRulesSummaries")
    if rules is None:
        return None
    steps = [{"name": str(r.get("rule")).rsplit(".", 1)[-1], "calls": _count(r.get("invocations")),
              "ms": (r.get("totalTime") or 0) / 1e6} for r in rules]
    return sorted(steps, key=lambda s: -s["ms"])


def _extra(qs: dict) -> dict:
    filters = qs.get("dynamicFiltersStats") or {}
    return {
        "states_ms": {k.removesuffix("Time"): _ms(qs.get(k)) for k in (
            "queuedTime", "resourceWaitingTime", "dispatchingTime", "planningTime", "startingTime", "executionTime",
            "finishingTime")},
        # never `simplifiedDomain`: it holds values of the data
        "dynamic_filters": {
            "total": _count(filters.get("totalDynamicFilters")),
            "completed": _count(filters.get("dynamicFiltersCompleted")),
            "collection_ms": [_ms(d.get("collectionDuration")) for d in filters.get("dynamicFilterDomainStats") or []][:100],
        },
    }


# ---------------------------------------------------------------- stages and tasks
def _stages(info: dict) -> list[dict]:
    """All stages, the one that produces the result first. Newer versions have a list with ids in `subStages`,
    older ones a tree."""
    listed = info.get("stages")
    if isinstance(listed, dict):
        root = listed.get("outputStageId")
        return sorted(listed.get("stages") or [], key=lambda s: s.get("stageId") != root)
    out, todo = [], [info.get("outputStage")]
    while todo:
        stage = todo.pop(0)
        if stage:
            out.append(stage)
            todo += stage.get("subStages") or []
    return out


def _id(stage: Any) -> str:
    """`20250101_000000_00001_abcde.3` -> `3`."""
    return str(stage["stageId"] if isinstance(stage, dict) else stage).rsplit(".", 1)[-1]


def _node(task: dict) -> str:
    return str((task.get("taskStatus") or {}).get("nodeId"))


def _task_time(stats: dict) -> dict:
    pipelines = stats.get("pipelines") or []
    return {"units": _count(stats.get("totalDrivers")),
            "total_ms": total(_nanos(p.get("elapsedTime")) for p in pipelines) if pipelines else 0,
            "queued_ms": total(_nanos(p.get("queuedTime")) for p in pipelines) if pipelines else 0,
            "scheduled_ms": _ms(stats.get("totalScheduledTime")), "cpu_ms": _ms(stats.get("totalCpuTime")),
            "blocked_ms": _ms(stats.get("totalBlockedTime"))}


def _stage(stage: dict, workers: dict[str, str], created: float | None) -> dict:
    tasks = []
    for t in stage.get("tasks") or []:
        stats = t.get("stats") or {}
        rows = [_count(stats.get("physicalInputPositions")), _count(stats.get("internalNetworkInputPositions"))]
        tasks.append({
            "worker": workers[_node(t)],
            "start_ms": _since(stats.get("createTime"), created), "end_ms": _since(stats.get("endTime"), created),
            "time": _task_time(stats),
            "rows_in": total(rows), "rows_out": _count(stats.get("outputPositions")),
            "input_bytes": _bytes(stats.get("physicalInputDataSize")),
            "exchange_bytes_in": _bytes(stats.get("internalNetworkInputDataSize")),
            "peak_memory_bytes": _bytes(stats.get("peakUserMemoryReservation")),
            "spilled_bytes": _sum(_bytes(o.get("spilledDataSize")) for p in stats.get("pipelines") or []
                                  for o in p.get("operatorSummaries") or []),
        })
    stats = stage.get("stageStats") or {}
    starts, ends = ([t[k] for t in tasks if t[k] is not None] for k in ("start_ms", "end_ms"))
    return {
        "id": _id(stage), "inputs": [_id(s) for s in stage.get("subStages") or []],
        "tasks": _count(stats.get("totalTasks")), "failed_tasks": _count(stats.get("failedTasks")),
        "start_ms": min(starts, default=None), "end_ms": max(ends, default=None),
        "time": sum_times([t["time"] for t in tasks]),
        **{k: total(t[k] for t in tasks) for k in ("rows_in", "rows_out", "input_bytes", "spilled_bytes")},
        "bytes_out": _bytes(stats.get("outputDataSize")),
        "peak_memory_bytes": _bytes(stats.get("peakUserMemoryReservation")),
        "task_list": tasks,
    }


# ---------------------------------------------------------------- operators
class _Plan:
    """What the operators of a stage need from its plan: names of tables and columns, join types, estimates, and which
    stages an exchange reads. Predicates stay out."""

    def __init__(self, stage: dict, inputs: list[dict]):
        plan = stage.get("plan") or {}
        self.nodes: dict[str, dict] = {}
        try:
            self._walk(json.loads(plan.get("jsonRepresentation") or "{}"))
        except (ValueError, TypeError, AttributeError, RecursionError):
            self.nodes = {}
        self.estimates = (plan.get("statsAndCosts") or {}).get("stats") or {}
        # plan node of the scan -> catalog.schema.table (a schema can be nested, `a.b`); the operator can name the filter above the scan instead
        self.tables = {str(k): str(t["tableName"]).rsplit(".", 1)[-1]
                       for k, t in (stage.get("tables") or {}).items() if isinstance(t, dict) and t.get("tableName")}
        self.files = {str(i.get("planNodeId")): i.get("connectorInfo") for i in inputs
                      if str(i.get("fragmentId")) == _id(stage) and isinstance(i.get("connectorInfo"), dict)}

    def _walk(self, node: dict) -> None:
        if node.get("id") is not None:
            self.nodes[str(node["id"])] = node
        for child in node.get("children") or []:
            self._walk(child)

    def descriptor(self, node_id: str) -> dict:
        return self.nodes.get(node_id, {}).get("descriptor") or {}

    def sources(self, node_id: str) -> list[str]:
        """The stages a remote source reads."""
        return re.findall(r"\d+", str(self.descriptor(node_id).get("sourceFragmentIds") or ""))

    def join(self, node_id: str) -> dict:
        d = self.descriptor(node_id)
        kind = _JOIN_TYPES.get(str(self.nodes.get(node_id, {}).get("name")))
        return {"type": kind, "distribution": _DISTRIBUTIONS.get(str(d.get("distribution")))}

    def keys(self, node_id: str, kind: str) -> list[str] | None:
        d = self.descriptor(node_id)
        if kind in ("join", "join_build"):
            pairs = re.findall(rf"(?:^|\()({_COLUMN}) = ({_COLUMN})(?:\)|$)", str(d.get("criteria") or ""))
            names = [n.strip('"') for pair in pairs for n in pair]
        elif kind == "local_exchange":
            names = _names(d.get("arguments"))
        else:
            names = [n for k in ("keys", "partitionBy", "orderBy") for n in _names(d.get(k))]
        return list(dict.fromkeys(names)) or None

    def partial(self, node_id: str) -> bool:
        """Whether every task does the node for its own rows only."""
        return self.descriptor(node_id).get("type") in ("PARTIAL", "INTERMEDIATE") or \
            str(self.nodes.get(node_id, {}).get("name")).endswith("Partial")


def _key(op: dict) -> tuple:
    return op.get("pipelineId"), op.get("operatorId")


def _name(op: dict) -> str:
    return str(op.get("operatorType")).removesuffix("Operator")


def _operator_ms(op: dict, kind: str) -> float | None:
    return _sum(_ms(op.get(f"{call}{kind}")) for call in ("addInput", "getOutput", "finish"))


def _parents(ops: list[dict]) -> dict[tuple, tuple | None]:
    """Who takes the output of each operator. In a pipeline every operator feeds the next one. A pipeline that does not
    leave the stage feeds the operator of the same plan node in another pipeline: the other end of a local exchange, or
    the join that probes the table it built. The operator that says so is not always the last one: a cross join
    collects its dynamic filter after the build."""
    pipelines: dict[Any, list[dict]] = {}
    for op in sorted(ops, key=lambda o: (o.get("pipelineId") or 0, o.get("operatorId") or 0)):
        pipelines.setdefault(op.get("pipelineId"), []).append(op)
    parents: dict[tuple, tuple | None] = {}
    for chain in pipelines.values():
        for op, up in pairwise(chain):
            parents[_key(op)] = _key(up)
        parents[_key(chain[-1])] = next((_key(o) for end in reversed(chain) for o in ops
                                         if o.get("planNodeId") == end.get("planNodeId")
                                         and _name(o) in _OTHER_END.get(_name(end), ())), None)
    return parents


def _operators(stage: dict, plan: _Plan, workers: dict[str, str], cache_known: bool, root: bool) -> list[dict]:
    sid, stats = _id(stage), stage.get("stageStats") or {}
    ops = stats.get("operatorSummaries") or []
    parents = _parents(ops)
    per_task: dict[tuple, list[tuple[str, dict]]] = {}
    for t in stage.get("tasks") or []:
        for p in (t.get("stats") or {}).get("pipelines") or []:
            for o in p.get("operatorSummaries") or []:
                per_task.setdefault(_key(o), []).append((workers[_node(t)], o))

    def op_id(key: tuple | None) -> str | None:
        return None if key is None else f"{sid}.{key[0]}.{key[1]}"

    out, producer = [], {}   # producer: plan node -> the operator with the node's rows
    for op in sorted(ops, key=lambda o: (o.get("pipelineId") or 0, o.get("operatorId") or 0)):
        name, node = _name(op), str(op.get("planNodeId"))
        kind = _KIND.get(name, "other")
        if name == "TaskOutput" and root:
            kind = "output"
        parts = per_task.get(_key(op), [])
        blocked = _ms(op.get("blockedWall"))
        times = sorted(((_operator_ms(o, "Wall") or 0, w) for w, o in parts))
        entry = {
            "id": op_id(_key(op)), "stage": sid, "parent": op_id(parents.get(_key(op))),
            "from_stages": (plan.sources(node) or None) if kind == "exchange_receive" else None,
            "name": str(op.get("operatorType"))[:100], "kind": kind, "plan_node": node,
            "units": _count(op.get("totalDrivers")),
            "time": {
                "scheduled_ms": _operator_ms(op, "Wall"), "cpu_ms": _operator_ms(op, "Cpu"), "blocked_ms": blocked,
                "blocked_on": (_BLOCKED_ON.get(name) or _BLOCKED_ON.get(kind)) if blocked else None,
                "tasks": {"count": len(times), "min_ms": times[0][0], "median_ms": median(t for t, _ in times),
                          "max_ms": times[-1][0], "max_worker": times[-1][1]} if times else None,
            },
            "rows_in": _count(op.get("inputPositions")), "rows_out": _count(op.get("outputPositions")),
            "bytes_in": _bytes(op.get("inputDataSize")), "bytes_out": _bytes(op.get("outputDataSize")),
            "peak_memory_bytes": _bytes(op.get("peakUserMemoryReservation")),
            "spilled_bytes": _bytes(op.get("spilledDataSize")),
            "join": plan.join(node) if kind in ("join", "join_build") else None,
            "keys": plan.keys(node, kind) if kind in ("join", "join_build", "aggregation", "sort", "top_n", "window")
            or name in ("LocalExchangeSource", "LocalMergeSource") else None,
            "scan": _scan(op, stats, plan, [o for _, o in parts], cache_known) if kind == "scan" else None,
        }
        if kind not in ("join_build", "exchange_send", "output") and name not in ("LocalExchangeSink", "DynamicFilterSource"):
            producer[node] = entry
        out.append(entry)
    split = {str(o.get("planNodeId")) for o in ops if _name(o) == "LookupOuter"}   # two operators share the rows
    for node, entry in producer.items():
        if node in split or plan.partial(node):
            continue
        entry["estimated_rows_out"] = _count((plan.estimates.get(node) or {}).get("outputRowCount"))
    return out


def _cache(o: dict, cache_known: bool) -> tuple[int | None, int | None, int | None]:
    """Bytes of a task's scan from the cache, loaded into the cache, and from storage. The metrics do not say which cache
    it was, and the two of Trino 484 differ:

    - Alluxio reads everything through the cache. A miss counts as loaded only: storage = loaded.
    - The memory cache (by default on the coordinator) takes no large files, which are then read without it and without
      metrics. A miss counts as loaded and as cached: storage = loaded + (input - cached).

    So `storage` is only given where it follows from the numbers, and None otherwise."""
    size, metrics = _bytes(o.get("physicalInputDataSize")), o.get("connectorMetrics") or {}
    hit, load = (_count(_metric(metrics, k)) for k in ("bytesReadFromCache", "bytesReadExternally"))
    if hit is None or load is None:
        # The Parquet and ORC readers pass on the metrics of the cache next to their own. Others (Avro) do not, so
        # what they read can come from a cache.
        reader = any(k.startswith(("ParquetReaderCompressionFormat_", "OrcReaderCompressionFormat_")) for k in metrics)
        return (0, 0, size) if cache_known and (reader or not size) else (None, None, None)
    if size is None or hit > size:   # a scan that was stopped early: the input was not counted to the end
        return None, load, None
    if hit == size:                  # the same for both
        return hit, load, load
    if cache_known and hit + load < size:   # Alluxio would have loaded at least what it did not have
        return hit, load, load + size - hit
    return hit, load, None


def _cache_known(version: str | None) -> bool:
    number = re.match(r"\d+", version or "")
    return bool(number) and int(number.group()) >= CACHE_METRICS_SINCE


def read_from_storage(info: dict, version: str | None) -> dict[tuple, int]:
    """Bytes from storage per scan (stage, pipeline, operator) of a query with cache metrics. The metrics leave out files
    that are too large for the memory cache, so these are added where the numbers prove them; elsewhere it is what was
    loaded into the cache. Empty when no scan has cache metrics: then nothing went through a cache."""
    out: dict[tuple, int] = {}
    seen = False
    for stage in _stages(info):
        for task in stage.get("tasks") or []:
            for pipeline in (task.get("stats") or {}).get("pipelines") or []:
                for o in pipeline.get("operatorSummaries") or []:
                    if "Scan" not in str(o.get("operatorType")):
                        continue
                    seen = seen or _metric(o.get("connectorMetrics"), "bytesReadExternally") is not None
                    _, loaded, storage = _cache(o, _cache_known(version))
                    read = loaded if storage is None else storage
                    if read is not None:
                        key = (_id(stage), *_key(o))
                        out[key] = out.get(key, 0) + read
    return out if seen else {}


def _scan(op: dict, stats: dict, plan: _Plan, parts: list[dict], cache_known: bool) -> dict:
    source = str(op.get("sourceId") or op.get("planNodeId"))
    if source not in plan.tables and len(plan.tables) == 1:   # versions without sourceId
        source = next(iter(plan.tables))
    report = (stats.get("splitSourceMetrics") or {}).get(source) or {}   # Iceberg's scan report, since Trino 476
    read = {k: _count(_metric(report, k)) for k in (
        "dataManifests", "skippedDataManifests", "dataFiles", "positionalDeleteFiles", "equalityDeleteFiles",
        "deletionVectorFiles")}
    in_snapshot = (plan.files.get(source) or {}).get("totalDataFiles")
    cached, loaded, from_storage = zip(*(_cache(o, cache_known) for o in parts), strict=True) if parts else ((), (), ())
    return {
        "table": plan.tables.get(source),
        "io": {
            "input_bytes": _bytes(op.get("physicalInputDataSize")), "input_rows": _count(op.get("physicalInputPositions")),
            "read_ms": _ms(op.get("physicalInputReadTime")), "cache_read_bytes": total(cached),
            "cache_loaded_bytes": total(loaded), "storage_bytes": total(from_storage),
            "written_bytes": 0, "written_rows": 0,
        },
        "planning_ms": _ms(_metric(report, "scanPlanningDuration")),
        "manifests": {"total": total([read["dataManifests"], read["skippedDataManifests"]]), "read": read["dataManifests"]},
        "files": {"total": int(in_snapshot) if str(in_snapshot).isdigit() else None, "read": read["dataFiles"]},
        "row_groups": {"total": None, "read": None},
        "delete_files": {"position": read["positionalDeleteFiles"], "equality": read["equalityDeleteFiles"],
                         "deletion_vector": read["deletionVectorFiles"]},
    }


# ---------------------------------------------------------------- exchanges and timeline
def _exchanges(stage: dict, plan: _Plan, workers: dict[str, str], ran_on: dict[str, set[str]]) -> list[dict]:
    """What every worker received from every remote source. The final query info no longer says from which worker, so it
    is only known when the sending stages ran on one."""
    received: dict[tuple, dict] = {}
    for t in stage.get("tasks") or []:
        for p in (t.get("stats") or {}).get("pipelines") or []:
            for o in p.get("operatorSummaries") or []:
                node = str(o.get("planNodeId"))
                if _KIND.get(_name(o)) != "exchange_receive" or not plan.sources(node):
                    continue
                e = received.setdefault((node, _node(t)), {"rows": [], "wire_bytes": [], "raw_bytes": []})
                e["rows"].append(_count(o.get("inputPositions")))
                e["wire_bytes"].append(_bytes(o.get("internalNetworkInputDataSize")))
                e["raw_bytes"].append(_bytes(o.get("inputDataSize")))
    out = []
    for (node, to), e in received.items():
        senders = set().union(*(ran_on.get(s, set()) for s in plan.sources(node)))
        out.append({"from_stages": plan.sources(node), "to_stage": _id(stage),
                    "from_worker": next(iter(senders)) if len(senders) == 1 else None, "to_worker": workers[to],
                    **{k: total(v) for k, v in e.items()}})
    return out


def _series(stage: dict) -> list[dict]:
    """The time series of the stage's operators (Trino records one per operator, in steps of 1, 2, 4... seconds)."""
    found = [(o.get("metrics") or {}).get("CPU and scheduled time usage over time")
             for o in (stage.get("stageStats") or {}).get("operatorSummaries") or []]
    return [s for s in found if isinstance(s, dict) and s.get("cpuNanosBuckets") and s.get("bucketWidthSeconds")]


def _timeline(stages: list[tuple[str, list[dict]]], created: float | None) -> dict | None:
    series = [s for _, found in stages for s in found]
    if not series or created is None:
        return None
    width = max(s["bucketWidthSeconds"] for s in series)
    start = min(s["startTimeEpochSeconds"] for s in series)
    end = max(s["startTimeEpochSeconds"] + s["bucketWidthSeconds"] * len(s["cpuNanosBuckets"]) for s in series)
    while (end - start) / width > MAX_BUCKETS - 1:
        width *= 2
    first = start // width
    buckets = (end - 1) // width - first + 1
    out = []
    for sid, found in stages:
        if not found:
            continue
        sums = {"cpuNanosBuckets": [0.0] * buckets, "wallNanosBuckets": [0.0] * buckets}
        for s in found:
            for name, values in sums.items():
                for i, nanos in enumerate(s.get(name) or []):
                    at = s["startTimeEpochSeconds"] + i * s["bucketWidthSeconds"]
                    values[at // width - first] += nanos / 1e6
        out.append({"stage": sid, "cpu_ms": sums["cpuNanosBuckets"], "scheduled_ms": sums["wallNanosBuckets"]})
    return {"start_ms": (first * width - created) * 1000, "bucket_ms": width * 1000, "buckets": buckets, "series": out}
