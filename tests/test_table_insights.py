"""Per-table reads, query phases and the original window of a replay."""

import json

import pytest

from ldbench import live, load, replay
from ldbench.engines import trino
from ldbench.engines.trino import extract_stats, scan_table_name, table_scans
from ldbench.report import loadreport


def _plan(node_id: str, table: str) -> str:
    return json.dumps({"id": "9", "name": "Output", "children": [
        {"id": node_id, "name": "TableScan", "descriptor": {"table": table}, "children": []}]})


def _op(stage: int, node: str, size: str, rows: int, read: str, cache=None, ext=None) -> dict:
    metrics = {}
    if cache is not None:
        metrics["bytesReadFromCache"] = {"@class": "x", "total": cache}
    if ext is not None:
        metrics["bytesReadExternally"] = {"@class": "x", "total": ext}
    return {"stageId": stage, "planNodeId": node, "operatorType": "TableScanOperator",
            "physicalInputDataSize": size, "physicalInputPositions": rows, "physicalInputReadTime": read,
            "connectorMetrics": metrics}


def test_scan_table_name():
    assert scan_table_name("iceberg:tpch.lineitem$data@123") == "iceberg.tpch.lineitem"
    assert scan_table_name("hive:web.page_views") == "hive.web.page_views"


def test_table_scans_matches_operators_to_tables_through_the_plan():
    info = {
        "stages": {"stages": [
            {"stageId": "q.1", "plan": {"jsonRepresentation": _plan("4", "iceberg:tpch.lineitem$data@1")}},
            {"stageId": "q.2", "plan": {"jsonRepresentation": _plan("4", "iceberg:tpch.orders$data@1")}},
            {"stageId": "q.3", "plan": {"jsonRepresentation": "not json"}},
        ]},
        "inputs": [{"catalogName": "iceberg", "schema": "tpch", "table": "lineitem", "columns": [1, 2, 3]},
                   {"catalogName": "iceberg", "schema": "tpch", "table": "orders", "columns": [1]}],
        "queryStats": {"operatorSummaries": [
            _op(1, "4", "1000B", 10, "2.00ms", cache=600, ext=400),
            _op(1, "4", "1000B", 10, "1.00ms", cache=1000, ext=0),
            _op(2, "4", "100B", 5, "1.00ms"),
            {"stageId": 1, "planNodeId": "9", "operatorType": "FilterAndProjectOperator"},
        ]},
    }
    rows = table_scans(info)
    assert [r["table"] for r in rows] == ["iceberg.tpch.lineitem", "iceberg.tpch.orders"]
    li = rows[0]
    assert li["bytes"] == 2000 and li["rows"] == 20 and li["read_ms"] == 3.0
    assert li["cache_bytes"] == 1600 and li["storage_bytes"] == 400 and li["columns"] == 3
    assert "cache_bytes" not in rows[1]


def test_table_scans_falls_back_to_the_only_table():
    info = {"inputs": [{"catalogName": "c", "schema": "s", "table": "t", "columns": []}],
            "queryStats": {"operatorSummaries": [_op(0, "0", "10B", 1, "0.00ms"),
                                                 {"stageId": 0, "planNodeId": "1", "operatorType": "Aggregation"}]}}
    assert [(r["table"], r["bytes"]) for r in table_scans(info)] == [("c.s.t", 10)]


def test_tables_round_trip_through_compact_events():
    acc: dict = {}
    load.add_table(acc, "c.s.big", {"bytes": 100, "rows": 3, "read_ms": 1.25, "cache_bytes": 100})
    load.add_table(acc, "c.s.big", {"bytes": 50, "rows": 1, "read_ms": 1.0, "storage_bytes": 50})
    load.add_table(acc, "c.s.small", {"bytes": 1, "junk": "x"})
    load.add_table(acc, None, {"bytes": 9})
    compact = load.compact_tables(acc)
    assert compact[0] == {"t": "c.s.big", "b": 150, "r": 4, "ms": 2.2, "c": 100, "s": 50}
    back = load.expand_tables(compact + [{"b": 1}, "junk"])
    assert [t["table"] for t in back] == ["c.s.big", "c.s.small"]
    assert back[0]["bytes"] == 150 and back[0]["cache_bytes"] == 100
    assert load.expand_tables("not a list") == []


def _ev(tables, wall, **kw):
    return {"tables": load.compact_tables(tables), "wall_ms": wall, **kw}


def test_table_breakdown_and_phases():
    events = [
        _ev({"c.s.a": {"bytes": 300, "cache_bytes": 300, "storage_bytes": 0}}, 100, planning_ms=10, queued_ms=1),
        _ev({"c.s.a": {"bytes": 100, "cache_bytes": 0, "storage_bytes": 100},
             "c.t.b": {"bytes": 100}}, 300, planning_ms=30, queued_ms=3),
    ]
    rows = load.table_breakdown(events)
    a = rows[0]
    assert a["table"] == "c.s.a" and a["queries"] == 2 and a["bytes"] == 400 and a["share"] == 0.8
    assert a["catalog"] == "c" and a["schema"] == "c.s" and a["cache_hit_ratio"] == 0.75
    assert "cache_hit_ratio" not in rows[1]
    ph = load.phases(events)
    assert set(ph) == {"queued", "planning"} and ph["planning"]["mean"] == 20


def test_audit_inputs_reads_the_event_listener_shapes():
    one = {"catalogName": "iceberg", "schema": "s", "table": "t", "physicalInputBytes": 10, "physicalInputRows": 2,
           "connectorMetrics": {"bytesReadFromCache": {"@class": "x", "total": 7}, "bytesReadExternally": 3}}
    want = [{"table": "iceberg.s.t", "bytes": 10, "rows": 2, "cache_bytes": 7, "storage_bytes": 3}]
    assert replay.audit_inputs(json.dumps([one])) == want
    assert replay.audit_inputs([json.dumps(one), "bad json", {"no": "table"}]) == want
    assert replay.audit_inputs([one]) == want
    assert replay.audit_inputs("garbage") == [] and replay.audit_inputs(None) == []


def test_original_summary_uses_copy_zero_and_the_audit_statistics():
    ev = [{"orig_state": "FINISHED", "orig_wall_ms": 100, "orig_queued_ms": 5, "orig_cpu_ms": 10,
           "orig_input_bytes": 1000, "orig_cache_bytes": 900, "orig_storage_bytes": 100, "orig_planning_ms": 7,
           "orig_tables": load.compact_tables({"c.s.t": {"bytes": 1000}})},
          {"orig_state": "FAILED", "orig_error_name": "X", "orig_wall_ms": 1, "orig_input_bytes": 5},
          {"orig_state": "FINISHED", "orig_wall_ms": 100, "copy": 1, "orig_input_bytes": 999}]
    s = load.original_summary(ev, {"window_s": 10, "speed": 2})
    assert s["executions"] == 2 and s["ok"] == 1 and s["qps"] == 0.05
    assert s["input_bytes_total"] == 1005 and s["cache_hit_ratio"] == 0.9
    assert s["phases"]["planning"]["p50"] == 7 and s["tables"][0]["table"] == "c.s.t"
    assert load.original_summary([{"wall_ms": 1}], {}) == {}


def test_replays_compare_against_the_original_window_first():
    def level(summary):
        return {"name": "s1-m1", "summary": summary, "resource_groups": []}

    orig = {"qps": 2.0, "wall_ms": {"p95": 1000}, "tables": [{"table": "c.s.t", "bytes": 10, "queries": 4}]}
    runs = [{"label": f"r{i}", "run_id": f"r{i}", "config_id": "x", "replay_window": {"from": "a", "to": "b"},
             "levels": [level({"qps": 2.0, "wall_ms": {"p95": wall}, "original": orig,
                               "tables": [{"table": "c.s.t", "bytes": 10, "queries": 4, "read_ms": 5}]})]}
            for i, wall in enumerate((500, 3000))]
    base = loadreport.original_entry(runs[0])
    assert base["label"] == "original" and base["levels"][0]["summary"] == orig
    c = loadreport._compare_original(runs)
    assert c["baseline"] == "original" and len(c["others"]) == 2
    m = c["others"][1]["levels"][0]["metrics"]["wall_p95_ms"]
    assert m["baseline"] == 1000 and m["value"] == 3000 and m["better"] is False
    t = c["others"][0]["levels"][0]["tables"][0]
    assert t["table"] == "c.s.t" and t["bytes"]["change"] == 0.0 and t["read_ms"]["baseline"] is None
    other_window = [runs[0], {**runs[1], "replay_window": {"from": "c", "to": "d"}}]
    assert loadreport._compare_original(other_window) is None
    assert loadreport.original_entry({"levels": [level({"qps": 1})]}) is None


def _with_tasks(*ops: dict) -> dict:
    ops = [{**o, "pipelineId": 0, "operatorId": i} for i, o in enumerate(ops)]
    return {"inputs": [{"catalogName": "c", "schema": "s", "table": "t", "columns": []}],
            "stages": {"stages": [{"stageId": "q.1", "tasks": [{"stats": {"pipelines": [{"operatorSummaries": ops}]}}]}]},
            "queryStats": {"operatorSummaries": ops}}


@pytest.mark.parametrize(("version", "ops", "expected"), [
    ("484", [("1000B", 100, 100)], 1000),                       # 900 B in files that the memory cache does not take
    ("484", [("1000B", 100, 0)], 900),
    ("484", [("1000B", 1000, 0)], 0),                           # all of it from the cache
    ("484", [("1000B", 600, 400)], 400),                        # Alluxio: 400 B missed; never less than what was loaded
    ("484", [("1000B", 100, 100), ("5000B", None, None)], 6000),   # a second scan, of large files only
    ("484", [("5000B", None, None)], 5000),                     # large files only, or no cache at all
    ("483", [("5000B", None, None)], None),
    ("483", [("1000B", 100, 100)], 100),                        # these numbers do not prove more
    (None, [("1000B", 100, 100)], 100),
])
def test_bytes_from_storage_include_files_the_memory_cache_does_not_take(version, ops, expected):
    info = _with_tasks(*(_op(1, "4", size, 1, "1.00ms", cache, ext) for size, cache, ext in ops))
    for o in info["queryStats"]["operatorSummaries"]:
        o["connectorMetrics"]["ParquetReaderCompressionFormat_ZSTD"] = {"total": 1}
    stats = extract_stats(info, version)
    assert stats.get("scan_bytes_read_storage") == expected
    assert stats["tables"][0].get("storage_bytes") == expected


def test_an_odd_query_info_does_not_fail_the_query():
    info = _with_tasks(_op(1, "4", "1000B", 1, "1.00ms", 100, 100))
    info["stages"]["stages"] = [None, 5]
    info["queryStats"]["operatorSummaries"][0]["connectorMetrics"]["bytesReadExternally"]["total"] = 7
    assert trino._read_from_storage(info, "484") == {}


@pytest.mark.parametrize(("version", "expected"), [("484", 900), ("483", 100), (None, 100)])
def test_a_replay_counts_the_original_as_the_replayed_query(version, expected):
    row = [{"catalogName": "c", "schema": "s", "table": "t", "physicalInputBytes": 1000, "connectorMetrics": {
        "bytesReadFromCache": {"total": 200}, "bytesReadExternally": 100}}]
    assert replay.audit_inputs(json.dumps(row), version)[0]["storage_bytes"] == expected


def test_an_original_without_its_input_size_has_no_storage_bytes():
    row = [{"catalogName": "c", "schema": "s", "table": "t"}]
    assert "storage_bytes" not in replay.audit_inputs(json.dumps(row), "484")[0]


@pytest.mark.parametrize(("cached", "ratio"), [(None, None), (0, 0.0), (5000, 0.5)])
def test_no_cache_hit_ratio_where_no_cache_is_reported(cached, ratio):
    ev = {"level": "l", "key": "q", "user": "u", "status": "ok", "start": 1.0, "end": 2.0, "sched": 1.0, "wall_ms": 1000,
          "input_bytes": 5000, "storage_bytes": 5000, "cache_bytes": cached}
    lv = {"name": "l", "start": 0.0, "end": 10.0}
    rows = loadreport.drilldown({"events": [ev]}, lv)["by_user"]
    assert [(r.get("cache_hit_ratio"), "cached" in r) for r in rows] == [(ratio, False)]
    now = live.LiveStats()
    now.level("l", 1)
    now.finished(ev)
    assert now.snapshot().get("cache_hit_ratio") == ratio
