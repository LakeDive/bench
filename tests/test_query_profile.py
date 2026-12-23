"""The common query profile: the format and its check, Trino's mapping (with answers of real clusters), and the way of a
profile from the engine to the site."""

import copy
import gzip
import json
import re
import shutil
import time
from pathlib import Path

import pytest

from ldbench import queryprofile, site, util
from ldbench.engines.trino import _duration_ms, _size_bytes
from ldbench.engines.trino.queryprofile import _names, _parents, _Plan, _stages, query_profile
from ldbench.findings import findings

DATA = Path(__file__).parent / "data"
INFO = {v: json.loads((DATA / f"trino_{v}_query_info.json").read_text()) for v in ("405", "484")}


def _trino(version: str = "484", info: dict | None = None) -> dict:
    info = info or INFO[version]
    return queryprofile.finish(query_profile(info, _duration_ms(info["queryStats"]["elapsedTime"]) + 25, version), "trino")


# ---------------------------------------------------------------- the format
def test_a_single_node_engine_reports_little_and_the_rest_is_null_and_listed():
    doc = queryprofile.finish({
        "wall_ms": 12.5, "phases_ms": {"planning": 2.25, "running": 10},
        "stages": [{"id": "main", "time": {"units": 4, "cpu_ms": 30.5}}],
        "operators": [{"id": "1", "stage": "main", "name": "HASH_JOIN", "kind": "join", "time": {"cpu_ms": 20}},
                      {"id": "2", "stage": "main", "parent": "1", "name": "SEQ_SCAN", "kind": "scan", "rows_out": 0,
                       "time": {"cpu_ms": 10.5}, "scan": {"table": "t"}}]}, "acme")
    assert doc["phases_ms"]["unaccounted"] == 0.25 and doc["phases_ms"]["queued"] is None
    assert doc["time"]["cpu_ms"] == 30.5 and doc["time"]["unaccounted_ms"] is None
    missing = set(doc["not_reported"])
    assert {"engine_ms", "phases_ms.queued", "time.total_ms", "workers", "storage", "timeline",
            "operators[].time.blocked_ms", "operators[].scan.files.read"} <= missing
    # reported somewhere, a measured zero, inside of a null object, or null with another meaning
    assert not {"operators[].rows_out", "phases_ms.planning", "workers[].time", "storage.source", "operators[].parent",
                "operators[].join", "operators[].estimated_rows_out", "time.unaccounted_ms"} & missing


def test_every_field_has_a_description_and_every_object_is_closed():
    def walk(node: dict, path: str) -> None:
        full = queryprofile.resolve(node)
        assert path.endswith("[]") or path == "" or full.get("description"), path
        if "properties" in full:
            assert full["additionalProperties"] is False and set(full["required"]) == set(full["properties"]), path
        for name, child in full.get("properties", {}).items():
            if (path, name) != ("", "format"):
                walk(child, f"{path}.{name}")
        if "items" in full:
            walk(full["items"], path + "[]")

    walk(queryprofile.schema(), "")


@pytest.mark.parametrize(("part", "message"), [
    (None, "must be a dict"),
    ({}, "wall_ms"),
    ({"wall_ms": -1}, "wall_ms"),
    ({"wall_ms": 1, "cut": []}, "filled in by ldbench"),
    ({"wall_ms": 1, "sql": "SELECT 1"}, "the document has a field the format does not know"),
    ({"wall_ms": 1, "rows_out": "3"}, "rows_out"),
    ({"wall_ms": 1, "io": {"read_ms": float("nan")}}, "not JSON"),
    ({"wall_ms": 1, "workers": [{"id": "node-1.example.com"}]}, "workers[0].id must match"),
    ({"wall_ms": 1, "stages": [{"id": "a"}, {"id": "a"}]}, "two stages with one id"),
    ({"wall_ms": 1, "stages": [{"id": "a", "inputs": ["b"]}]}, "stages[0].inputs is not in the document"),
    ({"wall_ms": 1, "operators": [{"id": "1", "stage": "a", "name": "x", "kind": "scan"}]}, "operators[0].stage is not in"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "operators": [
        {"id": "1", "stage": "a", "name": "x", "kind": "scan", "parent": "2"},
        {"id": "2", "stage": "a", "name": "x", "kind": "scan", "parent": "1"}]}, "is above itself"),
    ({"wall_ms": 1, "stages": [{"id": "a"}, {"id": "b"}], "operators": [
        {"id": "1", "stage": "a", "name": "x", "kind": "scan", "parent": "2"},
        {"id": "2", "stage": "b", "name": "x", "kind": "scan"}]}, "parent in another stage"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "exchanges": [
        {"from_stages": ["a"], "to_stage": "a", "to_worker": "w1"}]}, "a worker of exchanges[0] is not in"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "timeline": {
        "start_ms": 0, "bucket_ms": 1, "buckets": 2, "series": [{"stage": "a", "cpu_ms": [1]}]}}, "one value per bucket"),
    ({"wall_ms": 1, "extra": {"a": {}, "b": {}}}, "extra"),
    ({"wall_ms": 1, "extra": {"a": {"b": [{"sql": "SELECT 1"}]}}}, "extra must be number"),
    ({"wall_ms": 1, "extra": {"a": {"John Smith": 1}}}, "extra must be named by"),
    ({"wall_ms": 1, "stages": [{"id": "10.0.0.1"}]}, "stages[0].id must match"),
    ({"wall_ms": 1, "stages": [{"id": "node:8080"}]}, "stages[0].id must match"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "operators": [
        {"id": "1", "stage": "a", "name": "'x' = name", "kind": "scan"}]}, "operators[0].name must match"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "operators": [
        {"id": "1", "stage": "a", "name": "x", "kind": "scan", "plan_node": "s3://b"}]}, "plan_node must match"),
    # numbers that cannot be right
    ({"wall_ms": 10, "phases_ms": {"running": 10000}}, "phases_ms are longer than wall_ms"),
    ({"wall_ms": 1, "stages": [{"id": "a", "time": {"total_ms": 10, "blocked_ms": 100}}]}, "time has parts that are longer"),
    ({"wall_ms": 1, "time": {"units": 1}, "stages": [{"id": "a", "time": {"total_ms": 10, "blocked_ms": 10**6}}]},
     "stages[0].time has parts that are longer than total_ms"),
    ({"wall_ms": 1, "stages": [{"id": "a", "time": {"cpu_ms": 100, "scheduled_ms": 1}}]}, "more cpu_ms than scheduled_ms"),
    ({"wall_ms": 1, "time": {"cpu_ms": 5}, "stages": [{"id": "a", "time": {"cpu_ms": 100}}]},
     "time and stages[].time do not add up: cpu_ms"),
    ({"wall_ms": 1, "stages": [{"id": "a", "time": {"units": 100}}], "workers": [{"id": "w1", "time": {"units": 3}}]},
     "time and workers[].time do not add up: units"),
    ({"wall_ms": 1, "workers": [{"id": "w1"}], "stages": [
        {"id": "a", "time": {"cpu_ms": 100}, "task_list": [{"worker": "w1", "time": {"cpu_ms": 3}}]}]},
     "stages[0].time and its task_list do not add up"),
    ({"wall_ms": 1, "io": {"input_bytes": 5, "cache_read_bytes": 6}}, "io: more cache_read_bytes than input_bytes"),
    ({"wall_ms": 1, "io": {"storage_bytes": 5}, "storage": {"source": "engine", "requests": [
        {"op": "GET", "purpose": "data", "count": 1, "bytes": 6}, {"op": "PUT", "purpose": "write", "count": 1, "bytes": 5}]}},
     "io.storage_bytes is not the sum"),
])
def test_what_breaks_the_format_is_refused(part, message):
    with pytest.raises(queryprofile.InvalidProfile, match=re.escape(message)):
        queryprofile.finish(part, "acme")


def test_what_an_engine_writes_is_not_part_of_what_it_read():
    requests = [{"op": "GET", "purpose": "data", "count": 1, "bytes": 6}, {"op": "PUT", "purpose": "write", "count": 1, "bytes": 5}]
    queryprofile.finish({"wall_ms": 1, "io": {"storage_bytes": 6}, "storage": {"source": "engine", "requests": requests}}, "x")


@pytest.mark.parametrize("part", [
    {"stages": [{"id": "a", "inputs": ["node-1.secret.example.com"]}]},
    {"workers": [{"id": "secret"}]},
    {"workers": [{"id": "w1", "s3://secret": 1}]},
    {"secret": 1},
    {"extra": {"secret 10.0.0.1": 3}},
    {"extra": {"a": {"b": {"c": "secret"}}}},
    {"stages": [{"id": "secret"}, {"id": "secret"}]},
    {"storage": {"source": "secret", "requests": []}},
    {"rows_out": "secret"},
])
def test_an_error_does_not_repeat_what_the_engine_wrote(part, tmp_path):
    with pytest.raises(queryprofile.InvalidProfile) as e:
        queryprofile.finish({"wall_ms": 1, **part}, "acme")
    assert "secret" not in str(e.value)
    with pytest.raises(queryprofile.InvalidProfile) as e:
        queryprofile.read(tmp_path / "secret.json.gz")
    assert "secret" not in str(e.value)


def test_long_and_unusual_names_do_not_cost_the_profile():
    def named(table, keys, name="x"):
        doc = queryprofile.finish({"wall_ms": 1, "stages": [{"id": "a"}], "operators": [
            {"id": "1", "stage": "a", "name": name, "kind": "scan", "keys": keys, "scan": {"table": table}}]}, "acme")
        return doc["operators"][0]["scan"]["table"], doc["operators"][0]["keys"], doc["operators"][0]["name"], doc["cut"]

    assert named("orders$files", ["a", "b$1"]) == ("orders$files", ["a", "b$1"], "x", [])
    assert named("t" * 301, ["c" * 129], "x" * 101) == ("t" * 128, ["c" * 128], "x" * 100, [])
    for odd in ("s3://bucket/x?key", "tenant.t", "t = 'John'", "t\n", ""):
        assert named(odd, [odd, "a"])[:2] == (None, ["a"])
        assert named(odd, [odd])[1] is None
    keys, cut = named("t", [f"k{i}" for i in range(25)])[1::2]
    assert len(keys) == 20 and cut == [{"what": "operators[].keys", "kept": 20, "total": 25}]


def test_unusual_versions_and_operator_names_do_not_cost_the_profile_or_leak():
    def named(version="1", name="x", query_id="1"):
        doc = queryprofile.finish({
            "wall_ms": 1, "engine": {"version": version}, "query_id": query_id, "planning": {"steps": [{"name": name}]},
            "stages": [{"id": "a"}], "operators": [{"id": "1", "stage": "a", "name": name, "kind": "other"}]}, "acme")
        assert doc["planning"]["steps"][0]["name"] == doc["operators"][0]["name"]
        return doc["engine"]["version"], doc["operators"][0]["name"], doc["query_id"]

    for version, expected in {"484": "484", "485-SNAPSHOT": "485-SNAPSHOT", "1.2.3 (Debian)": "1.2.3 (Debian)",
                              "484 (abc/def)": "484", "484-company@host": "484", "3.5.1/x": "3.5.1", "company@host": None,
                              "10.0.0.1:8080": None, "s3://bucket/484": None, "": None}.items():
        assert named(version=version)[0] == expected
    for name, expected in {"Scan (1)": "Scan (1)", "Foo/Bar": "Foo", "HashAggregation[1]": "HashAggregation",
                           "Filter name = 'John'": "Filter", "Scan s3://bucket/x": "Scan"}.items():
        assert named(name=name)[1] == expected
    assert named(query_id="user@host")[2] is None and named(query_id="20261223_1-a")[2] == "20261223_1-a"


def test_a_task_may_be_blocked_for_longer_than_it_lasted():
    """Trino counts like this when tasks are retried. The statement is checked strictly."""
    odd = {"units": 8, "total_ms": 900, "queued_ms": 70, "scheduled_ms": 640, "cpu_ms": 80, "blocked_ms": 340}
    usual = {"units": 40, "total_ms": 8000, "queued_ms": 100, "scheduled_ms": 7000, "cpu_ms": 2000, "blocked_ms": 900}
    part = {"wall_ms": 1000, "workers": [{"id": "w1", "time": odd}, {"id": "w2", "time": usual}], "stages": [
        {"id": "1", "time": odd, "task_list": [{"worker": "w1", "time": odd}]}, {"id": "2", "time": usual}]}
    doc = queryprofile.finish(part, "acme")
    assert [t["unaccounted_ms"] for t in (doc["time"], doc["workers"][0]["time"], doc["stages"][0]["time"],
                                          doc["stages"][0]["task_list"][0]["time"])] == [-150, -150, -150, -150]
    with pytest.raises(queryprofile.InvalidProfile, match=re.escape("/v1: time has parts that are longer than total_ms")):
        queryprofile.finish({"wall_ms": 1000, "stages": part["stages"][:1], "workers": part["workers"][:1]}, "acme")


def test_a_document_from_before_a_new_field_stays_valid(tmp_path, monkeypatch):
    """data/query_profile_v1.json is frozen: never change it. When this test fails, published profiles would no longer be
    shown, and the change needs a new version of the format."""
    data = (DATA / "query_profile_v1.json").read_bytes()
    file, frozen = tmp_path / "q.json.gz", json.loads(data)
    file.write_bytes(gzip.compress(data))
    known = queryprofile.read(file)
    assert {k: v for k, v in known.items() if k in frozen and k != "not_reported"} == {
        k: v for k, v in frozen.items() if k != "not_reported"}
    grown = copy.deepcopy(queryprofile.schema())
    for node in (grown, grown["properties"]["phases_ms"], grown["definitions"]["operator"], grown["definitions"]["pruning"]):
        node["properties"]["new_ms"] = {"type": ["number", "null"], "description": "x"}
        node["required"].append("new_ms")
    monkeypatch.setattr(queryprofile, "schema", lambda: grown)
    queryprofile._validator.cache_clear()
    try:
        doc = queryprofile.read(file)
        assert doc["new_ms"] is None and all(o["new_ms"] is None for o in doc["operators"])
        assert [p for p in doc["not_reported"] if "new_ms" in p] == [
            "phases_ms.new_ms", "operators[].new_ms", "operators[].scan.manifests.new_ms", "operators[].scan.files.new_ms",
            "operators[].scan.row_groups.new_ms", "new_ms"]
        file.write_bytes(gzip.compress(json.dumps({k: v for k, v in frozen.items() if k != "wall_ms"}).encode()))
        with pytest.raises(queryprofile.InvalidProfile, match="wall_ms"):   # only what can be null is added
            queryprofile.read(file)
    finally:
        monkeypatch.undo()
        queryprofile._validator.cache_clear()


@pytest.mark.parametrize("change", [
    lambda d: d["phases_ms"].update(planning=d["phases_ms"]["planning"] + 1),
    lambda d: d["phases_ms"].update(unaccounted=0.5),
    lambda d: d["stages"][0]["time"].update(blocked_ms=0),
    lambda d: d["workers"][0]["time"].update(unaccounted_ms=None),
])
def test_parts_that_do_not_add_up_are_refused(change):
    doc = _trino()
    queryprofile.check(doc)
    change(doc)
    with pytest.raises(queryprofile.InvalidProfile, match="add up|without total_ms"):
        queryprofile.check(doc)


def _large(stages: int, tasks: int, chain: int) -> dict:
    """`stages` stages; stage i costs i ms. Every stage has a chain of operators, the last one costs the most."""
    ops = [{"id": f"{s}.{i}", "stage": str(s), "parent": f"{s}.{i - 1}" if i else None, "name": "Op", "kind": "other",
            "time": {"scheduled_ms": s + (1000 if i == chain - 1 else 0)}} for s in range(stages) for i in range(chain)]
    return {"wall_ms": 1, "workers": [{"id": f"w{t}"} for t in range(1, tasks + 1)], "operators": ops,
            "stages": [{"id": str(s), "inputs": [str(s - 1)] if s else [], "time": {"scheduled_ms": s},
                        "task_list": [{"worker": f"w{t}", "time": {"cpu_ms": 0, "scheduled_ms": s / tasks}, "rows_in": t}
                                      for t in range(1, tasks + 1)]}
                       for s in range(stages)],
            "exchanges": [{"from_stages": [str(s - 1)], "to_stage": str(s), "wire_bytes": s} for s in range(1, stages)]}


def test_large_plans_are_cut_and_say_so():
    doc = queryprofile.finish(_large(stages=320, tasks=60, chain=12), "acme")
    cut = {c["what"]: (c["kept"], c["total"]) for c in doc["cut"]}
    assert set(cut) == {"stages", "stages[].task_list", "operators", "exchanges"}
    assert cut["stages"] == (len(doc["stages"]), 320) and len(doc["stages"]) <= 300
    assert cut["operators"] == (len(doc["operators"]), 3840) and len(doc["operators"]) <= 3000
    assert doc["time"]["scheduled_ms"] == sum(range(320))      # totals are made before cutting
    assert "319" in {s["id"] for s in doc["stages"]} and "0" not in {s["id"] for s in doc["stages"]}
    # a kept operator is never without the ones above it
    ids = {o["id"] for o in doc["operators"]}
    assert "319.11" in ids and all(o["parent"] is None or o["parent"] in ids for o in doc["operators"])
    assert len(json.dumps(doc, separators=(",", ":"))) <= queryprofile.MAX_BYTES
    assert queryprofile.finish(_large(3, 2, 2), "acme")["cut"] == []


def test_the_tasks_with_the_most_work_are_kept():
    part = _large(1, 60, 1)
    for t, task in enumerate(part["stages"][0]["task_list"], 1):
        task["time"] = {"scheduled_ms": t}
    part["stages"][0]["time"] = {"scheduled_ms": 60 * 61 / 2}
    kept = queryprofile.finish(part, "acme")["stages"][0]["task_list"]
    assert [t["worker"] for t in kept] == [f"w{i}" for i in range(60, 10, -1)]


def test_a_long_chain_of_operators_is_cut_in_no_time():
    part = _large(1, 1, 20_000)   # with a walk to the top per operator: minutes
    started = time.monotonic()
    doc = queryprofile.finish(part, "acme")
    assert time.monotonic() - started < 20
    # the most expensive one is at the end, and what is above it comes first
    assert [o["id"] for o in doc["operators"]] == [f"0.{i}" for i in range(3000)]


def test_other_long_lists_are_cut_too():
    workers = [{"id": f"w{i}", "time": {"scheduled_ms": i}} for i in range(1, 1101)]
    doc = queryprofile.finish({
        "wall_ms": 1, "workers": workers, "planning": {"steps": [{"name": f"s{i}"} for i in range(150)]},
        "stages": [{"id": "a", "inputs": ["a"] * 1200, "time": {"scheduled_ms": 1100 * 1101 / 2},
                    "task_list": [{"worker": "w1"}]}],
        "operators": [{"id": "1", "stage": "a", "name": "x", "kind": "scan", "time": {
            "tasks": {"count": 1, "min_ms": 1, "median_ms": 1, "max_ms": 1, "max_worker": "w1"}}}],
        "timeline": {"start_ms": 0, "bucket_ms": 1, "buckets": 1001, "series": [{"stage": "a", "cpu_ms": [0] * 1001}]},
    }, "acme")
    assert {c["what"]: (c["kept"], c["total"]) for c in doc["cut"]} == {
        "workers": (1000, 1100), "planning.steps": (100, 150), "stages[].inputs": (1000, 1200), "timeline.series": (0, 1)}
    assert doc["workers"][0]["id"] == "w101" and doc["timeline"] is None


def test_the_storage_section_of_the_proxy_fits(tmp_path):
    section = {"source": "proxy", "requests": [
        {"op": "GET", "purpose": "footer", "count": 3, "bytes": 24576, "ms": {"p50": 1.5, "p95": 2.25}, "retries": None,
         "throttled": 0}]}
    doc = queryprofile.add_storage(_trino(), section)
    assert doc["storage"] == section and "storage" not in doc["not_reported"]
    assert "storage.requests[].retries" in doc["not_reported"]
    assert queryprofile.add_storage(doc, {"source": "proxy", "requests": []})["storage"]["requests"] == []   # measured: none
    for broken in ({"error": "x"}, {**section, "source": "guess"},
                   {"source": "proxy", "requests": [{**section["requests"][0], "purpose": "metadata"}]}):
        with pytest.raises(queryprofile.InvalidProfile):
            queryprofile.add_storage(doc, broken)


def test_a_file_that_is_no_profile_is_refused(tmp_path):
    good = tmp_path / "good.json.gz"
    size = queryprofile.write(good, _trino())
    assert size == good.stat().st_size and queryprofile.read(good) == _trino()
    data = good.read_bytes()
    for name, content in {"text": b"{}", "cut": data[:-20], "flipped": data[:40] + b"\0\0\0\0" + data[44:],
                          "json": gzip.compress(b"{"), "deep": gzip.compress(b"[" * 200_000), "empty": gzip.compress(b"{}"),
                          "bomb": gzip.compress(b" " * (queryprofile.MAX_BYTES * 20))}.items():
        file = tmp_path / f"{name}.json.gz"
        file.write_bytes(content)
        with pytest.raises(queryprofile.InvalidProfile):
            queryprofile.read(file)
    with pytest.raises(queryprofile.InvalidProfile):
        queryprofile.read(tmp_path / "missing.json.gz")


# ---------------------------------------------------------------- Trino: the answers of real clusters
def _tree(doc: dict) -> list[tuple]:
    names = {o["id"]: o["name"].removesuffix("Operator") for o in doc["operators"]}
    return [(o["id"], names[o["id"]], names.get(o["parent"])) for o in doc["operators"]]


@pytest.mark.parametrize("version", ["405", "484"])
def test_trino_times_add_up(version):
    doc, qs = _trino(version), INFO[version]["queryStats"]
    phases = doc["phases_ms"]
    assert phases["analysis"] > 0 and phases["planning"] > 0 and phases["running"] > 0 and phases["queued"] is not None
    assert (phases["starting"] is None) == (version == "405")
    # a SELECT: what is left after the tasks is the client fetching rows, not a commit
    assert phases["result"] == pytest.approx(_duration_ms(qs["finishingTime"]), abs=0.001) and phases["finishing"] is None
    assert sum(v or 0 for v in phases.values()) == pytest.approx(doc["wall_ms"], abs=0.01)
    assert abs(phases["unaccounted"]) < 1
    t = doc["time"]
    assert t["units"] == qs["totalDrivers"] == sum(s["time"]["units"] for s in doc["stages"])
    assert t["cpu_ms"] < t["scheduled_ms"] < t["blocked_ms"] < t["total_ms"]
    assert abs(t["unaccounted_ms"]) < 0.05 * t["total_ms"]     # what Trino does not measure, and its rounding
    for a, b in (("workers", "stages"), ("stages", None)):
        parts = sum(x["time"]["scheduled_ms"] for x in doc[a])
        assert parts == pytest.approx(sum(x["time"]["scheduled_ms"] for x in doc[b]) if b else t["scheduled_ms"])
    # milliseconds after the engine accepted the statement; the stage with the result ends last
    assert all(0 < s["start_ms"] < s["end_ms"] <= doc["engine_ms"] for s in doc["stages"])
    assert doc["stages"][0]["end_ms"] > 0.8 * doc["engine_ms"]
    # the operators explain the scheduled time of their stage
    for s in doc["stages"]:
        ops = sum(o["time"]["scheduled_ms"] for o in doc["operators"] if o["stage"] == s["id"])
        assert ops <= s["time"]["scheduled_ms"] * 1.02 + 0.1


@pytest.mark.parametrize("version", ["405", "484"])
def test_the_end_of_a_statement_that_writes_is_finishing(version):
    phases = _trino(version, {**INFO[version], "updateType": "INSERT"})["phases_ms"]
    expected = _duration_ms(INFO[version]["queryStats"]["finishingTime"])
    assert phases["finishing"] == pytest.approx(expected, abs=0.001) and phases["result"] is None


@pytest.mark.parametrize("version", ["405", "484"])
def test_the_numbers_are_those_of_trino(version):
    """Every size and count is compared with the raw answer, in which all of them are different and none is 0."""
    info, n = copy.deepcopy(INFO[version]), 0
    sizes = ("inputDataSize", "outputDataSize", "peakUserMemoryReservation", "spilledDataSize", "internalNetworkInputDataSize")
    for stage in _stages(info):
        for stats in [stage["stageStats"], *(p for t in stage["tasks"] for p in t["stats"]["pipelines"])]:
            for o in stats["operatorSummaries"]:
                for k in sizes:
                    n += 1
                    o[k] = f"{1000 + n}B"
        stage["stageStats"]["failedTasks"] = n + 5000
    info["queryStats"]["physicalInputReadTime"] = "77.00ms"
    doc, qs = _trino(version, info), info["queryStats"]
    raw = {f"{s['stageId'].rsplit('.', 1)[-1]}.{o['pipelineId']}.{o['operatorId']}": o
           for s in _stages(info) for o in s["stageStats"]["operatorSummaries"]}
    assert set(raw) == {o["id"] for o in doc["operators"]}
    for o in doc["operators"]:
        r = raw[o["id"]]
        assert (o["bytes_in"], o["bytes_out"], o["peak_memory_bytes"], o["spilled_bytes"]) == tuple(
            _size_bytes(r[k]) for k in sizes[:4])
        assert (o["rows_in"], o["rows_out"], o["units"]) == (r["inputPositions"], r["outputPositions"], r["totalDrivers"])
        assert o["time"]["blocked_ms"] == pytest.approx(_duration_ms(r["blockedWall"]), abs=0.001)
        if o["scan"]:
            assert o["scan"]["io"]["read_ms"] == pytest.approx(_duration_ms(r["physicalInputReadTime"]), abs=0.001)
            assert o["scan"]["io"]["input_rows"] == r["physicalInputPositions"] > 0
    assert doc["io"]["read_ms"] == 77 and doc["io"]["input_rows"] == qs["physicalInputPositions"]
    assert doc["memory"]["peak_user_bytes"] == _size_bytes(qs["peakUserMemoryReservation"])
    spilled = 0
    for s, r in zip(doc["stages"], _stages(info), strict=True):
        assert (s["failed_tasks"], s["tasks"]) == (r["stageStats"]["failedTasks"], r["stageStats"]["totalTasks"])
        assert (s["bytes_out"], s["peak_memory_bytes"]) == tuple(
            _size_bytes(r["stageStats"][k]) for k in ("outputDataSize", "peakUserMemoryReservation"))
        tasks = [o for t in r["tasks"] for p in t["stats"]["pipelines"] for o in p["operatorSummaries"]]
        assert s["spilled_bytes"] == sum(_size_bytes(o["spilledDataSize"]) for o in tasks)
        spilled += s["spilled_bytes"]
        received = [o for o in tasks if o["operatorType"] in ("ExchangeOperator", "MergeOperator")]
        got = [e for e in doc["exchanges"] if e["to_stage"] == s["id"]]
        for field, key in (("raw_bytes", "inputDataSize"), ("wire_bytes", "internalNetworkInputDataSize")):
            assert sum(e[field] for e in got) == sum(_size_bytes(o[key]) for o in received)
    assert doc["spilled_bytes"] == spilled > 0


def test_spilled_bytes_of_a_statement_without_stages():
    info = copy.deepcopy(INFO["484"])
    for k in ("outputStage", "stages"):
        info.pop(k, None)
    info["queryStats"]["spilledDataSize"] = "4321B"
    doc = _trino("484", info)
    assert doc["stages"] == [] and doc["spilled_bytes"] == 4321


def _pipelines(*chains) -> list[dict]:
    return [{"pipelineId": p, "operatorId": i, "operatorType": f"{name}Operator", "planNodeId": node}
            for p, chain in enumerate(chains) for i, (name, node) in enumerate(chain)]


def test_the_build_side_of_every_join_hangs_below_the_join():
    # the pipelines of Trino 484 for a cross join with a dynamic filter, and for a right join
    cross = _parents(_pipelines([("Exchange", "9"), ("LocalExchangeSink", "8")],
                                [("LocalExchangeSource", "8"), ("NestedLoopBuild", "2"), ("DynamicFilterSource", "2")],
                                [("ScanFilterAndProject", "7"), ("NestedLoopJoin", "2"), ("TaskOutput", "1")]))
    assert cross == {(0, 0): (0, 1), (0, 1): (1, 0), (1, 0): (1, 1), (1, 1): (1, 2), (1, 2): (2, 1), (2, 0): (2, 1),
                     (2, 1): (2, 2), (2, 2): None}
    right = _parents(_pipelines([("Exchange", "9"), ("DynamicFilterSource", "6"), ("HashBuilder", "6")],
                                [("LookupOuter", "6"), ("TaskOutput", "1")],
                                [("Exchange", "5"), ("LookupJoin", "6"), ("TaskOutput", "1")]))
    assert right[0, 2] == (2, 1) and [k for k, up in right.items() if up is None] == [(1, 1), (2, 2)]


def _plan(*nodes: dict, tables: dict | None = None) -> _Plan:
    return _Plan({"stageId": "q.1", "tables": tables,
                  "plan": {"jsonRepresentation": json.dumps({"id": "0", "name": "Output", "children": list(nodes)})}}, [])


def test_keys_partial_steps_and_tables_of_a_plan():
    plan = _plan({"id": "1", "name": "SemiJoin", "descriptor": {"criteria": "custkey = custkey_0"}},
                 {"id": "2", "name": "InnerJoin", "descriptor": {"criteria": "(a = b) AND (c = \"d\")"}},
                 {"id": "3", "name": "Aggregate", "descriptor": {"type": "INTERMEDIATE"}},
                 {"id": "4", "name": "TopNPartial"}, {"id": "5", "name": "Aggregate", "descriptor": {"type": "FINAL"}},
                 {"id": "6", "name": "InnerJoin", "descriptor": {"criteria": "(a = 'x')"}},
                 tables={"7": {"tableName": "iceberg.tenant.sub.customer"}})
    assert plan.keys("1", "join") == ["custkey", "custkey_0"] and plan.keys("2", "join_build") == ["a", "b", "c", "d"]
    assert plan.keys("6", "join") is None
    assert [plan.partial(str(i)) for i in range(1, 6)] == [False, False, True, True, False]
    assert plan.tables == {"7": "customer"}


@pytest.mark.parametrize("version", ["405", "484"])
def test_trino_operators_form_one_tree_per_stage(version):
    doc = _trino(version)
    tops = [(o["stage"], o["kind"]) for o in doc["operators"] if o["parent"] is None]
    assert [s for s, _ in tops] == [s["id"] for s in doc["stages"]]
    assert [k for _, k in tops] == ["output"] + ["exchange_send"] * (len(tops) - 1)
    tree = {(name, up) for _, name, up in _tree(doc)}
    assert {("HashBuilder", "LookupJoin"), ("LocalExchangeSink", "LocalExchangeSource")} <= tree
    joins = [o for o in doc["operators"] if o["kind"] in ("join", "join_build")]
    assert len(joins) == 2 and all(o["join"] == {"type": "inner", "distribution": "broadcast"} for o in joins)
    assert all(o["keys"] == ["o_custkey", "c_custkey"] for o in joins)
    scans = {o["scan"]["table"]: o["scan"] for o in doc["operators"] if o["kind"] == "scan"}
    assert set(scans) == {f"d{version}", "customer"}
    assert sum(s["io"]["input_bytes"] for s in scans.values()) == doc["io"]["input_bytes"] > 0
    assert doc["rows_out"] == 5


def test_trino_484_reports_cache_deletes_estimates_and_a_timeline():
    doc = _trino()
    scans = {o["scan"]["table"]: o["scan"] for o in doc["operators"] if o["kind"] == "scan"}
    assert scans["d484"]["files"] == {"total": 1, "read": 1} and scans["d484"]["manifests"]["read"] == 1
    assert scans["d484"]["delete_files"]["position"] >= 1 and scans["customer"]["delete_files"]["position"] == 0
    assert doc["not_reported"] == ["phases_ms.finishing", "storage", "operators[].scan.row_groups.total", "operators[].scan.row_groups.read"]
    info = copy.deepcopy(INFO["484"])
    for stage in info["stages"]["stages"]:
        for report in (stage["stageStats"].get("splitSourceMetrics") or {}).values():
            report["skippedDataManifests"]["total"] = 4
    assert {(m["total"], m["read"]) for o in _trino(info=info)["operators"] if o["scan"]
            for m in [o["scan"]["manifests"]]} == {(5, 1)}
    line = doc["timeline"]
    assert sum(sum(s["scheduled_ms"]) for s in line["series"]) == pytest.approx(
        sum(o["time"]["scheduled_ms"] for o in doc["operators"]), rel=0.02)
    assert line["start_ms"] <= 0 or line["start_ms"] < doc["engine_ms"]
    estimated = [o for o in doc["operators"] if o["estimated_rows_out"] is not None]
    assert len({o["plan_node"] + o["stage"] for o in estimated}) == len(estimated) > 3
    # a partial aggregation gets the estimate of its input: "1500 expected, 5 got" would say nothing
    aggregations = [(o["rows_out"], o["estimated_rows_out"]) for o in doc["operators"] if o["kind"] == "aggregation"]
    assert (5, 5) in aggregations and any(e is None for _, e in aggregations)
    assert [s["name"] for s in doc["planning"]["steps"]] and doc["planning"]["cpu_ms"] > 0


def test_trino_405_says_what_it_does_not_report():
    missing = set(_trino("405")["not_reported"])
    assert {"phases_ms.starting", "planning.cpu_ms", "planning.steps", "timeline", "io.storage_bytes",
            "operators[].scan.io.cache_read_bytes", "operators[].scan.files.read"} <= missing


SIZE = 79059   # what the scan of customer reads


def _scan_operators(info: dict):
    """The scans of customer: (summary of the stage, those of its tasks)."""
    for stage in info["stages"]["stages"]:
        if any(t["tableName"].endswith(".customer") for t in stage["tables"].values()):
            tasks = [o for t in stage["tasks"] for p in t["stats"]["pipelines"] for o in p["operatorSummaries"]]
            return [o for o in tasks if "Scan" in o["operatorType"]]
    raise AssertionError("no scan of customer")


@pytest.mark.parametrize(("version", "metrics", "expected"), [
    ("484", {}, (0, 0, SIZE)),                                                         # not through a cache
    ("484", {"bytesReadFromCache": SIZE, "bytesReadExternally": 0}, (SIZE, 0, 0)),     # all from a cache
    ("484", {"bytesReadFromCache": SIZE, "bytesReadExternally": 10**6}, (SIZE, 10**6, 10**6)),   # a whole file loaded
    # small files from the memory cache, large ones without it: these are not in the metrics
    ("484", {"bytesReadFromCache": 100, "bytesReadExternally": 0}, (100, 0, SIZE - 100)),
    ("484", {"bytesReadFromCache": 100, "bytesReadExternally": 100}, (100, 100, SIZE)),
    # the memory cache and large files, or Alluxio and some misses
    ("484", {"bytesReadFromCache": 100, "bytesReadExternally": SIZE}, (100, SIZE, None)),
    ("484", {"bytesReadFromCache": SIZE + 1, "bytesReadExternally": 0}, (None, 0, None)),   # input not counted to the end
    ("484", None, (None, None, None)),                                                 # a reader that says nothing (Avro)
    ("483", {}, (None, None, None)),                                                   # nobody knows
    ("483", {"bytesReadFromCache": 100, "bytesReadExternally": 0}, (100, 0, None)),
    ("485-SNAPSHOT", {}, (0, 0, SIZE)),
    ("my-build", {}, (None, None, None)),
])
def test_cache_and_storage_bytes_of_a_scan(version, metrics, expected):
    info = copy.deepcopy(INFO["484"])
    scans = _scan_operators(info)
    for o in scans:
        o["connectorMetrics"] = {} if metrics is None else {
            k: {"total": v} for k, v in {"ParquetReaderCompressionFormat_ZSTD": 1, **metrics}.items()}
    assert len(scans) == 1
    doc = _trino(version, info)
    io = next(o["scan"]["io"] for o in doc["operators"] if o["scan"] and o["scan"]["table"] == "customer")
    assert io["input_bytes"] == SIZE
    assert (io["cache_read_bytes"], io["cache_loaded_bytes"], io["storage_bytes"]) == expected
    if expected[2] is None:   # the total is not known either
        assert doc["io"]["storage_bytes"] is None


def test_a_sender_is_named_only_when_it_is_the_only_one():
    doc = _trino()
    ran_on = {s["id"]: {t["worker"] for t in s["task_list"]} for s in doc["stages"]}
    assert doc["exchanges"]
    for e in doc["exchanges"]:
        senders = set().union(*(ran_on[s] for s in e["from_stages"]))
        assert e["from_worker"] == (min(senders) if len(senders) == 1 else None)
        assert e["to_worker"] in ran_on[e["to_stage"]]
    received = sum(e["wire_bytes"] for e in doc["exchanges"])
    assert received == sum(w["exchange_bytes_in"] for w in doc["workers"]) > 0


# Strings of the query info that may be in a profile, by the key they have there. Everything else is replaced below.
MAY_APPEAR = {"queryId", "stageId", "operatorType", "planNodeId", "sourceId", "tableName", "rule", "id", "name",
              "keys", "criteria", "distribution", "orderBy", "partitionBy", "arguments", "sourceFragmentIds", "fragmentId",
              "table", "@class", "outputStageId", "subStages"}
NUMBER = re.compile(r"[\d.]+\s*[A-Za-z]{0,2}|\d{4}-\d\d-\d\dT[\d:.]+Z|NaN")


def _mark(value, key: str = ""):
    """The query info with LEAK in every string that is neither a number nor of a field that may appear."""
    if isinstance(value, dict):
        return {k: _mark(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_mark(v, key) for v in value]
    if key == "jsonRepresentation":
        return json.dumps(_mark(json.loads(value)))
    if not isinstance(value, str) or key in MAY_APPEAR or NUMBER.fullmatch(value) or value in ("PARTIAL", "INTERMEDIATE"):
        return value
    return value + " LEAK"


@pytest.mark.parametrize("version", ["405", "484"])
def test_no_secrets_and_no_data_in_a_profile(version):
    info = _mark(INFO[version])
    plan = json.dumps(info)
    assert plan.count("LEAK") > 40 and "topsecret" in plan and "simplifiedDomain" in plan and "ldbench LEAK" in plan
    text = json.dumps(_trino(version, info))
    nodes = {t["taskStatus"]["nodeId"] for s in _stages(info) for t in s["tasks"]}
    for secret in ("LEAK", "topsecret", "1997", "http", "s3://", "tpch_sf0_01", "session", *nodes):
        assert secret not in text, secret
    assert _trino(version, info)["operators"] == _trino(version)["operators"]


def test_names_with_other_characters_are_left_out_of_keys():
    assert _names("[a, b DESC NULLS LAST, c::bigint, \"d\"]") == ["a", "b", "c", "d"]
    assert _names("[\"my secret\", 'x', 42, f(a), a + 1]") == ["a"]
    # nothing inside of a constant or a call is a name
    assert _names("[varchar(Smith, John Doe), b]") == ["b"] == _names("['Smith, John Doe', b]") == _names("[\"x, y z\", b]")
    assert _names("[f(g(Smith, John), Jane), b::varchar(10), 'it''s, me']") == ["b"]
    assert _names("[a, varchar(Smith, John") == [] == _names("[a, 'Smith, John")


# ---------------------------------------------------------------- the site
def test_the_site_adds_the_counted_requests(tmp_path):
    folder = tmp_path / "run" / "profiles" / "base" / "default" / "queries"
    get = {"op": "GET", "purpose": "data", "count": 300, "bytes": 9000, "ms": {"p50": 1.0, "p95": 2.0}, "retries": None,
           "throttled": 0}
    counted = {
        "q01": {"storage": {"source": "proxy", "requests": [get]}, "first_execution": {"source": "proxy", "requests": []}},
        "q02": {"storage": {"source": "proxy", "requests": []}},   # measured, and there was none
        "q03": {"error": "x"}, "q04": {"storage": {"source": "proxy", "requests": [{**get, "op": "<b>"}]}}, "q05": None,
        "q06": {"storage": None}}
    queries = [*counted, "q07"]
    for q in queries:
        queryprofile.write(folder / f"{q}.json.gz", _trino())
    prof = {"base/default": {"dir": "profiles/base/default", "query_profiles": {
        "queries": {q: {"file": f"queries/{q}.json.gz"} for q in queries}}}}

    def storage(section) -> dict:
        shutil.rmtree(tmp_path / "out", ignore_errors=True)
        (tmp_path / "out").mkdir()
        site._write_profile_assets(tmp_path / "run", {"profile": prof, "storage_requests": section}, tmp_path / "out")
        docs = {p.stem: json.loads(p.read_text()) for p in (tmp_path / "out" / "profiles").rglob("*.json")}
        assert all({**d, "storage": None, "not_reported": _trino()["not_reported"]} == _trino() for d in docs.values())
        assert all(("storage" in d["not_reported"]) is (d["storage"] is None) for d in docs.values())
        return {q: d["storage"] for q, d in docs.items()}

    none = dict.fromkeys(queries)
    assert storage({"configurations": {"base/default": {"queries": counted}}}) == {
        **none, "q01": counted["q01"]["storage"], "q02": counted["q02"]["storage"]}
    index = json.loads((tmp_path / "out" / "profile.json").read_text())["base/default"]["query_profiles"]["queries"]
    assert [q for q in queries if "300 requests read data" in str(index[q]["findings"])] == ["q01"]
    for other in (None, [], {"configurations": {"other/default": {"queries": counted}}},
                  {"configurations": {"base/default": {"error": "x"}}}):
        assert storage(other) == none


@pytest.mark.parametrize(("index", "count", "shown"), [(1, 1, 4040), (1, 2, 4000), (2, 2, 40), (1, 3, None)])
def test_the_site_adds_the_requests_of_the_profiled_statement(index, count, shown):
    """TPC-DS q14 has two statements and the profile is of one of them."""
    def section(n):
        return {"source": "proxy", "requests": [{"op": "GET", "purpose": "data", "count": n, "bytes": n, "ms": {
            "p50": 1.0, "p95": 2.0}, "retries": None, "throttled": 0}]}

    def added(q14):
        doc = {**_trino(), "statement": {"index": index, "count": count}}
        out = site._with_requests(doc, {"configurations": {"base": {"queries": {"q14": q14}}}}, "base", "q14")
        assert ("storage" in out["not_reported"]) is (out["storage"] is None)
        return out["storage"] and out["storage"]["requests"][0]["count"]
    whole = {"storage": section(4040)}
    assert added({**whole, "statements": [section(4000), section(40)]}) == shown
    assert added(whole) == (4040 if count == 1 else None)     # only the sum is known


def test_the_site_gets_checked_profiles_only(tmp_path):
    run, out = tmp_path / "run", tmp_path / "out"
    folder = run / "profiles" / "base" / "default" / "queries"
    size = queryprofile.write(folder / "q01.json.gz", _trino())
    util.write_json_gz(folder / "q02.json.gz", {**_trino(), "sql": "SELECT 1"})
    queryprofile.write(tmp_path / "outside.json.gz", _trino())
    queryprofile.write(folder / "q07.html.gz", _trino())
    queryprofile.write(folder / "q01.json" / "x.json.gz", _trino())   # its folder is the file of q01
    (folder / "q05.json.gz").symlink_to(tmp_path / "outside.json.gz")
    entries = {"q01": {"file": "queries/q01.json.gz", "bytes": size}, "q02": {"file": "queries/q02.json.gz", "bytes": 1},
               "q03": {"error": "TrinoUserError"}, "q04": {"file": "../../../../outside.json.gz", "bytes": 1},
               "q05": {"file": "queries/q05.json.gz", "bytes": 1}, "q06": {"file": "queries/q06.json.gz"},
               "q07": {"file": "queries/q07.html.gz"}, "q08": {"file": "queries/q01.json/x.json.gz"}}
    prof = {"base/default": {"errors": [], "dir": "profiles/base/default",
                             "query_profiles": {"format": queryprofile.FORMAT, "queries": entries}},
            "old/default": {"errors": [], "queries": {}}, "acme/default": {"not_supported": "x", "query_profiles": 1}}
    out.mkdir()
    site._write_profile_assets(run, {"profile": prof}, out)
    index = json.loads((out / "profile.json").read_text())
    written = out / "profiles" / "base" / "default" / "queries" / "q01.json"
    assert json.loads(written.read_text()) == _trino()
    found = index["base/default"]["query_profiles"]["queries"]["q01"].pop("findings")
    assert found == findings(_trino()) and found
    assert index["base/default"]["query_profiles"]["queries"] == {
        "q01": {"file": "queries/q01.json", "bytes": written.stat().st_size}, "q03": {"error": "TrinoUserError"},
        **{q: {"error": "not a valid query profile"} for q in ("q02", "q04", "q05", "q06", "q07", "q08")}}
    assert {k: v for k, v in index.items() if k != "base/default"} == {k: v for k, v in prof.items() if k != "base/default"}
    assert [p.name for p in out.rglob("*") if p.is_file()] == ["profile.json", "q01.json"]
    assert entries["q01"]["file"] == "queries/q01.json.gz"   # the run's own index is not changed


def test_findings_that_cannot_be_computed_do_not_stop_the_site(tmp_path):
    doc = queryprofile.finish({"wall_ms": 100, "phases_ms": {"queued": 60, "running": 40},
                               "time": {"scheduled_ms": 0.001, "cpu_ms": 0}, "io": {"read_ms": 1e307}}, "acme")
    queryprofile.write(tmp_path / "run" / "profiles" / "q01.json.gz", doc)
    prof = {"a": {"dir": "profiles", "query_profiles": {"queries": {"q01": {"file": "q01.json.gz"}}}}}
    out = site._write_query_profiles(tmp_path / "run" / "profiles", prof, tmp_path / "out")
    entry = out["a"]["query_profiles"]["queries"]["q01"]
    assert entry["findings"] is None and (tmp_path / "out" / entry["file"]).is_file()
