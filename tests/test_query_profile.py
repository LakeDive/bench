"""The common query profile: the format and its check, Trino's mapping (with answers of real clusters), and the way of a
profile from the engine to the site."""

import copy
import gzip
import json
import re
from pathlib import Path

import pytest

from ldbench import queryprofile, site, util
from ldbench.engines.trino import _duration_ms
from ldbench.engines.trino.queryprofile import _names, _stages, query_profile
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
    ({"wall_ms": 1, "sql": "SELECT 1"}, "must not contain {'sql'}"),
    ({"wall_ms": 1, "rows_out": "3"}, "rows_out"),
    ({"wall_ms": 1, "io": {"read_ms": float("nan")}}, "not JSON"),
    ({"wall_ms": 1, "workers": [{"id": "node-1.example.com"}]}, "workers[0].id must match"),
    ({"wall_ms": 1, "stages": [{"id": "a"}, {"id": "a"}]}, "two stages with one id"),
    ({"wall_ms": 1, "stages": [{"id": "a", "inputs": ["b"]}]}, "input stage ['b']"),
    ({"wall_ms": 1, "operators": [{"id": "1", "stage": "a", "name": "x", "kind": "scan"}]}, "stage ['a']"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "operators": [
        {"id": "1", "stage": "a", "name": "x", "kind": "scan", "parent": "2"},
        {"id": "2", "stage": "a", "name": "x", "kind": "scan", "parent": "1"}]}, "is above itself"),
    ({"wall_ms": 1, "stages": [{"id": "a"}, {"id": "b"}], "operators": [
        {"id": "1", "stage": "a", "name": "x", "kind": "scan", "parent": "2"},
        {"id": "2", "stage": "b", "name": "x", "kind": "scan"}]}, "parent in another stage"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "exchanges": [
        {"from_stages": ["a"], "to_stage": "a", "to_worker": "w1"}]}, "worker ['w1']"),
    ({"wall_ms": 1, "stages": [{"id": "a"}], "timeline": {
        "start_ms": 0, "bucket_ms": 1, "buckets": 2, "series": [{"stage": "a", "cpu_ms": [1]}]}}, "one value per bucket"),
    ({"wall_ms": 1, "extra": {"a": {}, "b": {}}}, "extra"),
])
def test_what_breaks_the_format_is_refused(part, message):
    with pytest.raises(queryprofile.InvalidProfile, match=re.escape(message)):
        queryprofile.finish(part, "acme")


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
                        "task_list": [{"worker": f"w{t}", "time": {"scheduled_ms": t}} for t in range(1, tasks + 1)]}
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
    assert doc["stages"][-1]["task_list"][0]["worker"] == "w60"
    # a kept operator is never without the ones above it
    ids = {o["id"] for o in doc["operators"]}
    assert "319.11" in ids and all(o["parent"] is None or o["parent"] in ids for o in doc["operators"])
    assert len(json.dumps(doc, separators=(",", ":"))) <= queryprofile.MAX_BYTES
    assert queryprofile.finish(_large(3, 2, 2), "acme")["cut"] == []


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
    assert doc["not_reported"] == ["storage", "operators[].scan.row_groups.total", "operators[].scan.row_groups.read"]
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
    assert [s["name"] for s in doc["planning"]["steps"]] and doc["planning"]["cpu_ms"] > 0


def test_trino_405_says_what_it_does_not_report():
    missing = set(_trino("405")["not_reported"])
    assert {"phases_ms.starting", "planning.cpu_ms", "planning.steps", "timeline", "io.storage_bytes",
            "operators[].scan.io.cache_read_bytes", "operators[].scan.files.read"} <= missing


def _scan_operators(info: dict):
    """The scans of customer: (summary of the stage, those of its tasks)."""
    for stage in info["stages"]["stages"]:
        if any(t["tableName"].endswith(".customer") for t in stage["tables"].values()):
            tasks = [o for t in stage["tasks"] for p in t["stats"]["pipelines"] for o in p["operatorSummaries"]]
            return [o for o in tasks if "Scan" in o["operatorType"]]
    raise AssertionError("no scan of customer")


@pytest.mark.parametrize(("version", "metrics", "expected"), [
    ("484", {}, (0, 0, "all")),                                                        # not through the cache
    ("484", {"bytesReadFromCache": 100, "bytesReadExternally": 0}, (100, 0, 0)),       # a hit
    ("484", {"bytesReadFromCache": 100, "bytesReadExternally": 100}, (100, 100, 100)),  # a miss: not 200
    ("483", {}, (None, None, None)),                                                   # nobody knows
    ("485-SNAPSHOT", {}, (0, 0, "all")),
    ("my-build", {}, (None, None, None)),
])
def test_cache_and_storage_bytes_of_a_scan(version, metrics, expected):
    info = copy.deepcopy(INFO["484"])
    scans = _scan_operators(info)
    for o in scans:
        o["connectorMetrics"] = {k: {"total": v} for k, v in metrics.items()}
    assert len(scans) == 1
    io = next(o["scan"]["io"] for o in _trino(version, info)["operators"]
              if o["scan"] and o["scan"]["table"] == "customer")
    everything = io["input_bytes"]
    assert (io["cache_read_bytes"], io["cache_loaded_bytes"], io["storage_bytes"]) == tuple(
        everything if e == "all" else e for e in expected)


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
    return value + " LEAK" if isinstance(value, str) and key not in MAY_APPEAR and not NUMBER.fullmatch(value) else value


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


# ---------------------------------------------------------------- the site
def test_the_site_gets_checked_profiles_only(tmp_path):
    run, out = tmp_path / "run", tmp_path / "out"
    folder = run / "profiles" / "base" / "default" / "queries"
    size = queryprofile.write(folder / "q01.json.gz", _trino())
    util.write_json_gz(folder / "q02.json.gz", {**_trino(), "sql": "SELECT 1"})
    queryprofile.write(tmp_path / "outside.json.gz", _trino())
    queryprofile.write(folder / "q07.html.gz", _trino())
    (folder / "q05.json.gz").symlink_to(tmp_path / "outside.json.gz")
    entries = {"q01": {"file": "queries/q01.json.gz", "bytes": size}, "q02": {"file": "queries/q02.json.gz", "bytes": 1},
               "q03": {"error": "TrinoUserError"}, "q04": {"file": "../../../../outside.json.gz", "bytes": 1},
               "q05": {"file": "queries/q05.json.gz", "bytes": 1}, "q06": {"file": "queries/q06.json.gz"},
               "q07": {"file": "queries/q07.html.gz"}}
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
        **{q: {"error": "not a valid query profile"} for q in ("q02", "q04", "q05", "q06", "q07")}}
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
