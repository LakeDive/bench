"""The common query profile, `ldbench.query_profile/v1`: where the time of one execution went, in one format for every
engine (docs/query-profile.md).

query_profile.schema.yaml defines every field. An engine's `query_profile` hook returns the part it knows; `finish()`
makes the document of it: missing fields become null and are listed in `not_reported`, the remainders
(`unaccounted`) are computed here, so that the parts add up for every engine, long lists are cut, and the result is
checked. The files come out of runs of code nobody reviewed, so readers use `read()`, which checks them again.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import zlib
from functools import cache
from pathlib import Path
from typing import Any

import fastjsonschema
import yaml

from .util import PACKAGE_DIR, write_json_gz

FORMAT = "ldbench.query_profile/v1"
# What a browser loads for one query; gzip makes it about 10x smaller. finish() cuts long lists to the schema's
# `maxItems`, and shorter if the document is still larger than this.
MAX_BYTES = 2 * 2**20
PHASES = ("queued", "analysis", "planning", "starting", "running", "finishing", "result", "client")
_SUM_TOLERANCE_MS = 0.05   # every number is rounded to 0.001 ms


class InvalidProfile(ValueError):
    """A document that breaks the format. The message is published: it names fields of the schema and positions, never
    anything the engine wrote."""


@cache
def schema() -> dict:
    return yaml.safe_load((PACKAGE_DIR / "query_profile.schema.yaml").read_text())


def _without_limits(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _without_limits(v) for k, v in node.items() if k not in ("maxItems", "maximum")}
    return [_without_limits(v) for v in node] if isinstance(node, list) else node


@cache
def _validator(limits: bool):
    return fastjsonschema.compile(schema() if limits else _without_limits(schema()))


# ---------------------------------------------------------------- the schema as a guide
def resolve(node: dict) -> dict:
    """A schema node with its `$ref` followed (the description next to the reference wins)."""
    if "$ref" not in node:
        return node
    return {**schema()["definitions"][node["$ref"].rsplit("/", 1)[1]], **{k: v for k, v in node.items() if k != "$ref"}}


def _options(node: dict) -> tuple[dict, bool]:
    """(what a value looks like, whether null is allowed)."""
    node = resolve(node)
    if "oneOf" in node:
        return resolve(next(o for o in node["oneOf"] if o.get("type") != "null")), True
    kind = node.get("type")
    return node, "null" in kind if isinstance(kind, list) else None in node.get("enum", ())


def _is(node: dict, kind: str) -> bool:
    return kind in (node.get("type") if isinstance(node.get("type"), list) else [node.get("type")])


def _fill(node: dict, value: Any) -> Any:
    """`value` with every missing field as null, every number rounded, long texts shortened and unusual ones left out
    (`x-drop`) or cut (`x-keep`). Fields the schema does not know stay, for the check to complain about."""
    node, nullable = _options(node)
    if _is(node, "object") and "properties" in node:
        if value is None and nullable:
            return None
        value = {} if value is None else value
        if not isinstance(value, dict):
            return value
        return {**{k: _fill(p, value.get(k)) for k, p in node["properties"].items()},
                **{k: v for k, v in value.items() if k not in node["properties"]}}
    if _is(node, "array"):
        if value is None:
            return None if nullable else []
        if not isinstance(value, (list, tuple)):
            return value
        items = [_fill(node["items"], v) for v in value]
        if "x-drop" in node["items"]:
            items = [v for v in items if v is not None] or None
        return items
    if isinstance(value, str) and _is(node, "string"):
        value = value[:node.get("maxLength")]
        if ("x-drop" in node or "x-keep" in node) and not re.fullmatch(node["pattern"], value):
            start = re.match(node["x-keep"], value) if "x-keep" in node else None
            # a name that must be there and has no usable start stays, for the check to refuse
            return start[0] if start else None if nullable or "x-drop" in node else value
        return value
    if isinstance(value, float) and math.isfinite(value):
        return round(value) if _is(node, "integer") else round(value, 3)
    return {} if value is None and _is(node, "object") else value


def _add_missing(node: dict, value: Any, path: str, added: dict[str, None]) -> None:
    """Fields that came into the format after the document was written, as null; `added` gets their paths."""
    node, _ = _options(node)
    if isinstance(value, dict):
        for k, p in node.get("properties", {}).items():
            here = f"{path}.{k}" if path else k
            if k in value:
                _add_missing(p, value[k], here, added)
            elif _options(p)[1]:
                value[k] = None
                if "x-null" not in resolve(p):
                    added[here] = None
    elif isinstance(value, list) and "items" in node:
        for v in value:
            _add_missing(node["items"], v, f"{path}[]", added)


def _not_reported(doc: dict) -> list[str]:
    """Paths that are null everywhere, without those where null means something else (`x-null`)."""
    seen: dict[str, bool] = {}   # path -> has a value somewhere

    def walk(node: dict, value: Any, path: str) -> None:
        means = resolve(node).get("x-null")
        node, _ = _options(node)
        if value is None:
            if not means:
                seen.setdefault(path, False)
            return
        seen[path] = True
        if isinstance(value, dict):
            for k, p in node.get("properties", {}).items():
                walk(p, value[k], f"{path}.{k}" if path else k)
        elif isinstance(value, list):
            for v in value:
                walk(node["items"], v, f"{path}[]")

    walk({**schema(), "properties": {k: v for k, v in schema()["properties"].items() if k not in ("not_reported", "extra")}},
         doc, "")
    return [p for p, has_value in seen.items() if not has_value]


# ---------------------------------------------------------------- sums
def total(values) -> float | None:
    """Sum of numbers; None as soon as one is not known, because the sum is not known then either."""
    values = list(values)
    return None if not values or any(v is None for v in values) else sum(values)


def sum_times(times: list[dict]) -> dict:
    """The `time` of several units of work together."""
    return {k: total(t.get(k) for t in times)
            for k in ("units", "total_ms", "queued_ms", "scheduled_ms", "cpu_ms", "blocked_ms")}


def _rest(whole: float | None, parts: list[float | None]) -> float | None:
    return None if whole is None else round(whole - sum(p or 0 for p in parts), 3) + 0.0   # no -0.0


def _time_objects(doc: dict):
    yield "time", doc["time"]
    for i, w in enumerate(doc["workers"] or []):
        yield f"workers[{i}].time", w["time"]
    for i, s in enumerate(doc["stages"]):
        yield f"stages[{i}].time", s["time"]
        for j, t in enumerate(s["task_list"] or []):
            yield f"stages[{i}].task_list[{j}].time", t["time"]


def _time_parts(t: dict) -> list:
    return [t["queued_ms"], t["scheduled_ms"], t["blocked_ms"]]


# ---------------------------------------------------------------- making a document
def finish(part: dict, engine: str, index: int = 1, count: int = 1) -> dict:
    """The document of what an engine's `query_profile` hook returned for statement `index` of `count`. Raises
    InvalidProfile when it breaks the format."""
    if not isinstance(part, dict):
        raise InvalidProfile(f"a query profile must be a dict, not {type(part).__name__}")
    ours = {"format", "statement", "cut", "not_reported"} & set(part)
    if ours:
        raise InvalidProfile(f"{sorted(ours)} are filled in by ldbench, not by the engine")
    doc = _fill(schema(), {**part, "engine": {"version": None, **(part.get("engine") or {}), "name": engine},
                           "phases_ms": {**(part.get("phases_ms") or {}), "client": None, "unaccounted": 0}})
    doc |= {"format": FORMAT, "statement": {"index": index, "count": count}, "cut": [], "not_reported": []}
    _check_schema(doc, limits=False)   # before anything is computed from it
    if part.get("time") is None:
        doc["time"] = _fill(schema()["properties"]["time"], sum_times([s["time"] for s in doc["stages"]]))
    phases = doc["phases_ms"]
    # two clocks and rounding: a negative difference shows up in `unaccounted`
    phases["client"] = None if doc["engine_ms"] is None else max(0, _rest(doc["wall_ms"], [doc["engine_ms"]]))
    phases["unaccounted"] = _rest(doc["wall_ms"], [phases[p] for p in PHASES])
    for _, t in _time_objects(doc):
        t["unaccounted_ms"] = _rest(t["total_ms"], _time_parts(t))
    _check_content(doc)
    not_reported = _not_reported(doc)
    doc = _cut(doc)
    doc["not_reported"] = not_reported
    check(doc)
    return doc


def _size(doc: dict) -> int:
    return len(json.dumps(doc, separators=(",", ":")).encode())


def _cost(x: dict) -> float:
    t = x["time"]
    return (t["scheduled_ms"] or t["cpu_ms"] or 0) + (t["blocked_ms"] or 0) * 1e-6   # blocked time only breaks ties


def _keep(items: list[dict], n: int, cost) -> list[dict]:
    """The `n` items that cost the most, in their order."""
    best = sorted(range(len(items)), key=lambda i: -cost(items[i]))[:n]
    return [items[i] for i in sorted(best)]


def _keep_operators(ops: list[dict], n: int) -> list[dict]:
    """The operators that cost the most, each with everything above it, so that the trees stay whole: an operator ranks
    as high as the most expensive one below it, and before those below it."""
    by_id, depth = {o["id"]: o for o in ops}, {}
    for o in ops:
        path = []
        while o and o["id"] not in depth:
            path.append(o["id"])
            depth[o["id"]] = 0
            o = by_id.get(o["parent"])
        above = depth[o["id"]] if o else 0
        for i, op in enumerate(reversed(path), 1):
            depth[op] = above + i
    rank = {o["id"]: _cost(o) for o in ops}
    for o in sorted(ops, key=lambda o: -depth[o["id"]]):
        if o["parent"] in rank:
            rank[o["parent"]] = max(rank[o["parent"]], rank[o["id"]])
    kept = set(sorted(by_id, key=lambda i: (-rank[i], depth[i]))[:n])
    return [o for o in ops if o["id"] in kept]


def _shorten(node: dict, value: Any, path: str, sizes: dict[str, list[int]]) -> Any:
    """`value` with every list that is still too long shortened to its first entries; `sizes` gets [kept, total]."""
    node, _ = _options(node)
    if isinstance(value, dict) and "properties" in node:
        return {k: _shorten(node["properties"][k], v, f"{path}.{k}" if path else k, sizes) for k, v in value.items()}
    if isinstance(value, list) and "items" in node:
        kept = value[:node.get("maxItems")]
        size = sizes.setdefault(path, [0, 0])
        size[0], size[1] = size[0] + len(kept), size[1] + len(value)
        return [_shorten(node["items"], v, f"{path}[]", sizes) for v in kept]
    return value


def _cut(doc: dict) -> dict:
    """The document within the size limits, with `cut` saying what is missing."""
    full, factor = doc, 1.0
    fields = schema()["properties"]
    max_tasks = schema()["definitions"]["stage"]["properties"]["task_list"]["maxItems"]
    while True:
        doc = {**full, "cut": []}

        def note(what: str, kept: int, of: int, doc: dict = doc) -> None:
            if kept < of:
                doc["cut"].append({"what": what, "kept": kept, "total": of})

        doc["stages"] = _keep(full["stages"], max(1, int(fields["stages"]["maxItems"] * factor)), _cost)
        note("stages", len(doc["stages"]), len(full["stages"]))
        ids = {s["id"] for s in doc["stages"]}
        tasks = max(1, int(max_tasks * factor))
        lists = [s["task_list"] or [] for s in full["stages"]]
        doc["stages"] = [{**s, "task_list": s["task_list"] and sorted(s["task_list"], key=lambda t: -_cost(t))[:tasks]}
                         for s in doc["stages"]]
        note("stages[].task_list", sum(len(s["task_list"] or []) for s in doc["stages"]), sum(map(len, lists)))
        if full["operators"] is not None:
            doc["operators"] = _keep_operators([o for o in full["operators"] if o["stage"] in ids],
                                               max(1, int(fields["operators"]["maxItems"] * factor)))
            note("operators", len(doc["operators"]), len(full["operators"]))
        if full["exchanges"] is not None:
            doc["exchanges"] = _keep([e for e in full["exchanges"] if e["to_stage"] in ids],
                                     max(1, int(fields["exchanges"]["maxItems"] * factor)), lambda e: e["wire_bytes"] or 0)
            note("exchanges", len(doc["exchanges"]), len(full["exchanges"]))
        if full["workers"] is not None:
            doc["workers"] = _keep(full["workers"], fields["workers"]["maxItems"], _cost)
            note("workers", len(doc["workers"]), len(full["workers"]))
        if full["timeline"]:
            series = full["timeline"]["series"]
            line = {**full["timeline"], "series": [s for s in series if s["stage"] in ids]}
            # too many buckets: without the timeline, as buckets cannot be left out of it
            doc["timeline"] = line if line["buckets"] <= fields["timeline"]["properties"]["buckets"]["maximum"] else None
            note("timeline.series", len(line["series"]) if doc["timeline"] else 0, len(series))
        if factor < 1 and full["extra"]:
            doc["extra"] = {}
            note("extra", 0, 1)
        sizes: dict[str, list[int]] = {}
        doc = _shorten(schema(), doc, "", sizes)
        for what, (kept, of) in sizes.items():
            note(what, kept, of, doc)
        # room for not_reported, which is added later
        if _size(doc) <= MAX_BYTES - 32 * 1024 or factor < 1e-4:
            return doc
        factor /= 2


def add_storage(doc: dict, section: dict) -> dict:
    """The document with the storage requests another source counted, e.g. the storage proxy."""
    doc = {**doc, "storage": section, "not_reported": []}
    _check_schema(doc)
    doc["not_reported"] = _not_reported(doc)
    check(doc)
    return doc


# ---------------------------------------------------------------- checking
def _least(whole: float, part_of_it: bool = False) -> float:
    """How far below zero an unaccounted rest may be: engines round to three digits and have clocks of their own. In a
    part of the statement (stage, worker, task) single measurements weigh more: a task that Trino could retry had 16%
    more time in its parts than it lasted. There the limit only finds wrong units."""
    return -1000 - whole if part_of_it else -50 - 0.05 * whole


def _check_schema(doc: Any, limits: bool = True) -> None:
    try:
        _validator(limits)(doc)
    except fastjsonschema.JsonSchemaValueException as e:
        # `e.message` starts with the path and can name unknown fields; a path below `extra` has the engine's names
        path = "extra" if e.path[1:2] == ["extra"] else e.name.partition(".")[2] or "the document"
        rule = "has a field the format does not know" if e.rule == "additionalProperties" else (
            e.message.removeprefix(e.name)[:300].strip())
        raise InvalidProfile(f"not a valid {FORMAT}: {path} {rule}") from None


def check(doc: Any) -> None:
    """Raises InvalidProfile unless `doc` follows the schema, fits the size limit, refers only to stages, operators and
    workers it has, and its parts add up. What is tested of the numbers is listed in docs/query-profile.md."""
    try:
        size = len(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode())
    except (TypeError, RecursionError, ValueError):   # ValueError: NaN and infinity
        raise InvalidProfile(f"not a valid {FORMAT}: a value is not JSON") from None
    if size > MAX_BYTES:
        raise InvalidProfile(f"not a valid {FORMAT}: larger than {MAX_BYTES} bytes")
    _check_schema(doc)
    _check_content(doc)


def _check_content(doc: dict) -> None:
    def expect(ok: Any, message: str) -> None:
        if not ok:
            raise InvalidProfile(f"not a valid {FORMAT}: {message}")

    phases = doc["phases_ms"]
    expect(abs(sum(phases[p] or 0 for p in PHASES) + phases["unaccounted"] - doc["wall_ms"]) <= _SUM_TOLERANCE_MS,
           "phases_ms do not add up to wall_ms")
    expect(phases["unaccounted"] >= _least(doc["wall_ms"]), "phases_ms are longer than wall_ms")
    for path, t in _time_objects(doc):
        expect(t["cpu_ms"] is None or t["scheduled_ms"] is None or t["cpu_ms"] <= 1.1 * t["scheduled_ms"] + 5,
               f"{path}: more cpu_ms than scheduled_ms")
        expect((t["total_ms"] is None) == (t["unaccounted_ms"] is None), f"{path}: unaccounted_ms without total_ms")
        if t["total_ms"] is not None:
            parts = sum(p or 0 for p in _time_parts(t)) + t["unaccounted_ms"]
            expect(abs(parts - t["total_ms"]) <= _SUM_TOLERANCE_MS, f"{path} does not add up to total_ms")
            expect(t["unaccounted_ms"] >= _least(t["total_ms"], path != "time"), f"{path} has parts that are longer than total_ms")

    def adds_up(whole: dict, parts: list[dict], what: str) -> None:
        for k, v in sum_times([p["time"] for p in parts]).items():
            if v is not None and whole[k] is not None:
                expect(abs(whole[k] - v) <= 1 + 0.01 * v, f"{what} do not add up: {k}")

    cut = {c["what"] for c in doc["cut"]}
    partial = "stages" in cut
    if not partial:
        adds_up(doc["time"], doc["stages"], "time and stages[].time")
    if "workers" not in cut:
        adds_up(doc["time"], doc["workers"] or [], "time and workers[].time")
    for i, s in enumerate(doc["stages"]):
        if "stages[].task_list" not in cut:
            adds_up(s["time"], s["task_list"] or [], f"stages[{i}].time and its task_list")
    for path, io in [("io", doc["io"]), *((f"operators[{i}].scan.io", o["scan"]["io"])
                                          for i, o in enumerate(doc["operators"] or []) if o["scan"])]:
        expect(None in (io["cache_read_bytes"], io["input_bytes"]) or io["cache_read_bytes"] <= io["input_bytes"],
               f"{path}: more cache_read_bytes than input_bytes")
    if doc["storage"] and doc["storage"]["source"] == "engine" and doc["io"]["storage_bytes"] is not None:
        got = [r["bytes"] for r in doc["storage"]["requests"] if r["op"] == "GET"]
        expect(None in got or sum(got) == doc["io"]["storage_bytes"],
               "io.storage_bytes is not the sum of the GET requests the engine counted")

    stages = {s["id"] for s in doc["stages"]}
    expect(len(stages) == len(doc["stages"]), "two stages with one id")
    workers = {w["id"] for w in doc["workers"] or []}

    def refers(ids, known, what: str) -> None:
        expect(all(i is None or i in known for i in ids), f"{what} is not in the document")

    def ran_on(ids, what: str) -> None:
        if "workers" not in cut:
            refers(ids, workers, what)

    for i, s in enumerate(doc["stages"]):
        if not partial:
            refers(s["inputs"], stages, f"stages[{i}].inputs")
        ran_on([t["worker"] for t in s["task_list"] or []], f"stages[{i}].task_list[].worker")
    ops = {o["id"]: o for o in doc["operators"] or []}
    expect(len(ops) == len(doc["operators"] or []), "two operators with one id")
    for n, o in enumerate(ops.values()):
        refers([o["stage"]], stages, f"operators[{n}].stage")
        refers([o["parent"]], ops, f"operators[{n}].parent")
        if not partial:
            refers(o["from_stages"] or [], stages, f"operators[{n}].from_stages")
        ran_on([(o["time"]["tasks"] or {}).get("max_worker")], f"operators[{n}].time.tasks.max_worker")
        expect(o["parent"] is None or ops[o["parent"]]["stage"] == o["stage"],
               f"operators[{n}] has a parent in another stage")
    connected: set[str] = set()   # operators known to end at a top operator
    for n, i in enumerate(ops):
        path: dict[str, None] = {}
        while i is not None and i not in connected:
            expect(i not in path, f"operators[{n}] is above itself")
            path[i] = None
            i = ops[i]["parent"]
        connected.update(path)
    for i, e in enumerate(doc["exchanges"] or []):
        refers([e["to_stage"], *([] if partial else e["from_stages"])], stages, f"a stage of exchanges[{i}]")
        ran_on([e["from_worker"], e["to_worker"]], f"a worker of exchanges[{i}]")
    if doc["timeline"]:
        for s in doc["timeline"]["series"]:
            refers([s["stage"]], stages, "a stage of the timeline")
            for k in ("cpu_ms", "scheduled_ms"):
                expect(s[k] is None or len(s[k]) == doc["timeline"]["buckets"], f"timeline {k} has not one value per bucket")


# ---------------------------------------------------------------- files
def write(path: Path, doc: dict) -> int:
    """Write a checked document; returns the size of the file."""
    write_json_gz(path, doc)
    return path.stat().st_size


def read(path: Path) -> dict:
    """A document from a file of a run, checked, with the fields that are newer than the file as null. Raises
    InvalidProfile for anything else."""
    try:
        with gzip.open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise InvalidProfile(f"larger than {MAX_BYTES} bytes")
        doc = json.loads(data)
    except (OSError, EOFError, zlib.error, RecursionError, ValueError) as e:   # not gzip, cut off, too deep, not JSON
        raise InvalidProfile(f"the file is not a query profile: {type(e).__name__}") from e
    added: dict[str, None] = {}
    _add_missing(schema(), doc, "", added)
    if added and isinstance(doc.get("not_reported"), list):
        doc["not_reported"] += added
    check(doc)
    return doc
