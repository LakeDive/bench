"""Findings of query profiles: every rule speaks where it should, and is silent where it must be."""

import copy
import json
import re
from pathlib import Path

import pytest
import yaml

from ldbench import findings as rules
from ldbench import queryprofile
from ldbench.engines.trino import _duration_ms
from ldbench.engines.trino.queryprofile import query_profile
from ldbench.findings import findings

DATA = Path(__file__).parent / "data"


def _trino(version: str) -> dict:
    info = json.loads((DATA / f"trino_{version}_query_info.json").read_text())
    return queryprofile.finish(query_profile(info, _duration_ms(info["queryStats"]["elapsedTime"]) + 25, version), "trino")


def _doc(**part) -> dict:
    """A quiet profile: one stage, one scan and one join, nothing stands out. `part` replaces fields of it."""
    base = {
        "wall_ms": 1000, "engine_ms": 990, "phases_ms": {"queued": 1, "analysis": 10, "planning": 20, "running": 959},
        "time": {"units": 4, "total_ms": 4000, "scheduled_ms": 1000, "cpu_ms": 900, "blocked_ms": 100, "queued_ms": 0},
        "io": {"input_bytes": 10**8, "input_rows": 10**6, "read_ms": 50, "cache_read_bytes": 0, "cache_loaded_bytes": 0,
               "storage_bytes": 10**8},
        "spilled_bytes": 0, "workers": [{"id": "w1", "exchange_bytes_in": 500}, {"id": "w2", "exchange_bytes_in": 500}],
        "stages": [_stage()], "operators": [_scan(), _join()]}
    return queryprofile.finish({**base, **part}, "acme")


def _stage(spent=(500, 500), **fields) -> dict:
    return {"id": "1", "tasks": len(spent), "failed_tasks": 0, "start_ms": 100, "end_ms": 900, "rows_in": 1000,
            "time": {"units": 4, "total_ms": 4000, "scheduled_ms": sum(spent)},
            "task_list": [{"worker": f"w{i % 2 + 1}", "rows_in": 500, "time": {"scheduled_ms": ms}}
                          for i, ms in enumerate(spent)], **fields}


def _scan(ms=300, rows=(10**6, 10**6), files=(5, 10), time=None, scan=None, **fields) -> dict:
    return {"id": "1.0", "stage": "1", "name": "Scan", "kind": "scan", "rows_in": rows[0], "rows_out": rows[1],
            "time": {"scheduled_ms": ms, "cpu_ms": ms, "blocked_ms": 0, **(time or {})},
            "scan": {"table": "orders", "files": dict(zip(("read", "total"), files, strict=True)),
                     "io": {"input_rows": rows[0], "input_bytes": 10**8}, **(scan or {})}, **fields}


def _join(rows=(10**6, 10**6), ms=300, **fields) -> dict:
    return {"id": "1.1", "stage": "1", "name": "Join", "kind": "join", "rows_in": rows[0], "rows_out": rows[1],
            "time": {"scheduled_ms": ms}, "join": {"type": "inner"}, **fields}


def _requests(**fields) -> dict:
    return {"source": "proxy", "requests": [{"op": "GET", "purpose": "data", "count": 1840, "bytes": 1840 * 40_000,
                                              "ms": {"p50": 12, "p95": 40}, "retries": 0, "throttled": 0, **fields}]}


def _rules(doc: dict) -> list[str]:
    return [f["rule"] for f in findings(doc)]


def _phases(**ms) -> dict:
    return {"phases_ms": {"queued": 0, "analysis": 0, "planning": 0, "running": 0, **ms}}


def _work(**ms) -> dict:
    return {"time": {"units": 4, "scheduled_ms": 1000, "cpu_ms": 900, **ms}}


def _split(*spent, **fields) -> dict:
    return {"stages": [_stage(spent, **fields)]}


def _ops(*ops) -> dict:
    return {"operators": list(ops)}


SEND = {"id": "1.2", "stage": "1", "name": "Send", "kind": "exchange_send", "time": {"scheduled_ms": 150}}
BUILD = {"id": "1.3", "stage": "1", "parent": "1.1", "name": "Build", "kind": "join_build", "time": {}}
WAIT = {"blocked_ms": 2000, "blocked_on": "scan_input"}
FEW = (2 * 10**6, 100)


def test_nothing_stands_out():
    assert findings(_doc()) == []


@pytest.mark.parametrize(("rule", "speaks", "text", "silent"), [
    ("phase", _phases(queued=400, running=590), "waited 400 ms before it was analyzed and planned (40% of the wall time)",
     [_phases(queued=90, running=900), _phases(queued=None, running=990)]),
    ("phase", {"engine_ms": 700, **_phases(running=700)}, "300 ms passed outside the engine", [{"engine_ms": None, **_phases(running=1000)}]),
    ("phase", _phases(running=500), "does not say what happened in 490 ms", [_phases(running=None)]),
    ("phase", _phases(starting=200, running=790), "Scheduling the first tasks took 200 ms", [_phases(starting=None, running=990)]),
    ("phase", _phases(finishing=200, running=790), "200 ms passed after the last task", [_phases(finishing=100, running=890)]),
    # planning alone when the engine has one number for both; parts of a phase are never added up
    ("planning", {**_phases(analysis=100, planning=300, running=590), "planning": {"steps": [
        {"name": "Reorder", "ms": 80, "calls": 1}, {"name": "Prune", "ms": 90, "calls": 9}]}},
     "Analysis and planning took 400 ms (40% of the wall time). The slowest step the engine names is Prune with 90 ms.",
     [_phases(analysis=100, planning=100, running=790), _phases(analysis=None, planning=None, running=990)]),
    ("planning", _phases(analysis=None, planning=300, running=690), "Planning took 300 ms (30%", []),
    ("expensive_operator", _ops(_scan(ms=600)), "Scan (orders) used 60% of the scheduled time",
     [_ops(_scan(ms=390)), _ops(_scan(ms=None)), {**_ops(_scan(ms=600)), **_work(scheduled_ms=None, cpu_ms=None)}]),
    ("reading", {"io": {"read_ms": 400, "input_bytes": 5 * 10**8}}, ("40% of the scheduled time was spent in read "
     "calls: 400 ms for 500.0 MB"), [{"io": {"read_ms": 200}}, {"io": {"read_ms": None}}]),
    ("off_cpu", _work(cpu_ms=300), "70% of the scheduled time was not CPU time: threads were held for 700 ms",
     [_work(cpu_ms=600), _work(cpu_ms=None), {**_work(scheduled_ms=40, cpu_ms=1), **_split(20, 20)}]),
    ("scan_waited", _ops(_scan(time=WAIT)), "The scan of orders was blocked for 2.00 s, 50% of the lifetime of all units of stage 1",
     [_ops(_scan(time={**WAIT, "blocked_on": None})), _ops(_scan(time={**WAIT, "blocked_ms": 1000})),
      {**_ops(_scan(time=WAIT)), **_split(500, 500, time={"scheduled_ms": 1000})},
      {**_ops(_scan(time=WAIT)), **_split(500, 500, end_ms=None)}]),
    ("task_skew", _split(700, 100, 100, 100, rows_in=2000), (
        "slowest of 4 tasks of stage 1 (on w1) was scheduled for 700 ms, 2.8x the average of 250 ms. It got 1.0x the average "
        "number of rows."),
     [_split(300, 300, 200, 200), _split(1000), _split(700, 100, 100, 100, tasks=None), 
      {"stages": [_stage((20, 1, 1, 1)), {"id": "2", "time": {"scheduled_ms": 977}}]},
      _split(700, 100, 100, 100, task_list=None)]),
    ("exchange", _ops(_scan(), SEND, {**SEND, "id": "1.4", "kind": "exchange_receive"}),
     "Sending and receiving data between stages took 30% of the scheduled time: 300 ms for 1.0 kB",
     [_ops(_scan(), SEND), _ops(_scan(), SEND, {**SEND, "id": "1.4", "time": {}})]),
    ("spill", {"spilled_bytes": 3 * 10**9, **_ops(_scan(), _join(spilled_bytes=2 * 10**9))},
     "3.0 GB were spilled to local disk because memory was short. Join (1.1) spilled the most: 2.0 GB.",
     [{"spilled_bytes": 0}, {"spilled_bytes": None}]),
    ("join_growth", _ops(_join((10**5, 3 * 10**6)), BUILD), (
        "Join (1.1) returned 30x the rows of its probe side: 3,000,000 rows from 100,000"), [_ops(_join((10**5, 9 * 10**5))), _ops(_join((10, 3000))), _ops(_join((None, 10**6))),
                      _ops(_join((0, 10**6))), _ops(_join((10**5, None)))]),
    ("join_growth", _ops(_join((10**5, 3 * 10**6))), "30x its input rows", []),
    ("estimate", _ops(_scan(rows=(2 * 10**6, 2 * 10**6), estimated_rows_out=1000)),
     "expected 1,000 rows from Scan (orders), it returned 2,000,000 (2,000x more).",
     [_ops(_scan(estimated_rows_out=None)), _ops(_scan(estimated_rows_out=200_000)), _ops(_scan(rows=(5, 9000), estimated_rows_out=0)),
      # rows once per task or worker: not comparable with an estimate
      _ops({**SEND, "kind": "exchange_receive", "rows_out": 10**7, "estimated_rows_out": 10}),
      _ops({**SEND, "kind": "aggregation", "rows_out": 4, "estimated_rows_out": 10**7})]),
    ("estimate", _ops(_join((10**6, 0), estimated_rows_out=10**6)), "returned 0 (1,000,000x fewer). Filters added while",
     # rows of an outer join without a partner can come from another operator
     [_ops(_join((10**6, 0), estimated_rows_out=10**6, join={"type": t})) for t in ("left", "right", "full", "other", None)]
     + [_ops(_join((10**6, 0), estimated_rows_out=10**6, join=None)), _ops(_join((10**6, 0)))]),
    ("low_selectivity", _ops(_scan(rows=FEW, files=(40, 40))),
     "The scan of orders read 2,000,000 rows and returned 100 (0.005%). It read 40 of 40 files.",
     [_ops(_scan(rows=(2 * 10**6, 10**5))), _ops(_scan(rows=(10**5, 1))), _ops(_scan(rows=(2 * 10**6, None))),
      _ops(_scan(rows=FEW, ms=10))]),
    ("little_per_file", _ops(_scan(files=(500, 500))), "read 500 files and only 200.0 kB from each",
     [_ops(_scan(files=(50, 50))), _ops(_scan(files=(None, 500))), _ops(_scan(files=(500, 500), scan={"io": {"input_bytes": None}}))]),
    ("delete_files", _ops(_scan(scan={"delete_files": {"position": 8, "equality": 4}})), (
        "applied 12 delete files or deletion vectors to 5 data files"), [_ops(_scan(scan={"delete_files": {"position": 9}})), _ops(_scan(files=(None, 5), scan={
         "delete_files": {"position": 50}}))]),
    ("cache_missed", {"io": {"input_bytes": 10**8, "cache_read_bytes": 10**8, "cache_loaded_bytes": 8 * 10**7,
                             "storage_bytes": 8 * 10**7}}, "cache was in use, but 80.0 MB came from storage for 100.0 MB",
     [{"io": {"input_bytes": 10**8, "cache_read_bytes": 9 * 10**7, "cache_loaded_bytes": 10**7, "storage_bytes": 10**7}},
      {"io": {"input_bytes": 10**8, "cache_read_bytes": None, "cache_loaded_bytes": None, "storage_bytes": 10**8}}]),
    ("small_requests", {"storage": _requests()}, (
        "1,840 requests read data from the storage, 40.0 kB each on average. Half of them took more than 12 ms."), [{"storage": None}, {"storage": _requests(count=20)}, {"storage": _requests(bytes=None)},
                                    {"storage": _requests(bytes=10**9)}, {"storage": _requests(purpose="footer")}]),
    ("storage_pushback", {"storage": _requests(throttled=3, retries=2, bytes=10**9)},
     "Requests to the object storage: 3 told to slow down, 2 repeated after a failure.", [{"storage": _requests(throttled=None, retries=None)}]),
    ("failed_tasks", _split(500, 500, failed_tasks=2), "2 tasks failed", [_split(500, 500, failed_tasks=None)]),
])
def test_a_rule_speaks_and_is_silent(rule, speaks, text, silent):
    found = [f for f in findings(_doc(**speaks)) if f["rule"] == rule]
    assert len(found) == 1 and text in found[0]["text"], found
    for part in silent:
        assert rule not in _rules(_doc(**part)), part


def _cache(size, stored) -> dict:
    return {"io": {"input_bytes": size, "cache_read_bytes": size, "cache_loaded_bytes": stored, "storage_bytes": stored}}


def _little_work(*ops) -> dict:
    return {**_ops(*ops), **_work(scheduled_ms=100, cpu_ms=100), **_split(50, 50)}


def test_sending_the_result_is_a_phase_of_its_own():
    assert [f["text"] for f in findings(_doc(**_phases(running=690, result=300)))] == [
        "Sending the result to the client took 300 ms after the work was done (30% of the wall time)."]
    assert _rules(_doc(**_phases(running=990, result=None))) == []


@pytest.mark.parametrize(("rule", "part", "just", "not_quite"), [
    ("phase", lambda ms: {"wall_ms": 200, "engine_ms": 200, **_phases(queued=ms, running=200 - ms)}, 50, 49),
    ("phase", lambda ms: _phases(queued=ms, running=990 - ms), 100, 99),
    ("phase", lambda ms: _phases(starting=ms, running=990 - ms), 150, 149),
    ("phase", lambda ms: _phases(result=ms, running=990 - ms), 200, 199),
    ("phase", lambda ms: _phases(finishing=ms, running=990 - ms), 150, 149),
    ("phase", lambda ms: {"engine_ms": 1000 - ms, **_phases(running=1000 - ms)}, 200, 199),
    ("phase", lambda ms: _phases(running=990 - ms), 200, 199),
    ("planning", lambda ms: _phases(planning=ms, running=990 - ms), 250, 249),
    ("expensive_operator", lambda ms: _ops(_scan(ms=ms)), 400, 399),
    ("reading", lambda ms: {"io": {"read_ms": ms}}, 300, 299),
    ("off_cpu", lambda ms: _work(cpu_ms=1000 - ms), 500, 499),
    ("task_skew", lambda ms: _split(ms, 1000 - ms), 875, 874),
    ("exchange", lambda ms: _ops(_scan(), {**SEND, "time": {"scheduled_ms": ms}}), 200, 199),
    ("scan_waited", lambda ms: _ops(_scan(time={**WAIT, "blocked_ms": ms})), 1200, 1199),
    ("delete_files", lambda n: _ops(_scan(files=(40, 40), scan={"delete_files": {"position": n}})), 40, 39),
    ("delete_files", lambda n: _ops(_scan(files=(1, 1), scan={"delete_files": {"position": n}})), 10, 9),
    # work: at least 5% of it, and at least 50 ms
    ("low_selectivity", lambda ms: {**_ops(_scan(rows=FEW, ms=ms)), **_work(scheduled_ms=2000), **_split(1000, 1000)}, 100, 99),
    ("low_selectivity", lambda ms: _little_work(_scan(rows=FEW, ms=ms)), 50, 49),
    ("expensive_operator", lambda ms: _little_work(_scan(ms=ms)), 50, 49),
    ("reading", lambda ms: {**_little_work(), "io": {"read_ms": ms}}, 50, 49),
    ("join_growth", lambda ms: _little_work(_join((10**5, 10**7), ms=ms)), 50, 49),
    ("estimate", lambda ms: _little_work(_scan(estimated_rows_out=1, ms=ms)), 50, 49),
    ("low_selectivity", lambda n: _ops(_scan(rows=(n, 1))), 10**6, 10**6 - 1),
    ("low_selectivity", lambda n: _ops(_scan(rows=(10**6, n))), 10**4, 10**4 + 1),
    ("join_growth", lambda n: _ops(_join((10**5, n))), 10**6, 10**6 - 1),
    ("join_growth", lambda n: _ops(_join((100, n))), 10**5, 10**5 - 1),
    ("estimate", lambda n: _ops(_scan(rows=(10**6, 10**6), estimated_rows_out=n)), 10**5, 10**5 + 1),
    ("estimate", lambda n: _ops(_scan(rows=(n, n), estimated_rows_out=1)), 10**5, 10**5 - 1),
    ("little_per_file", lambda n: _ops(_scan(files=(n, n), scan={"io": {"input_bytes": 1000}})), 100, 99),
    ("little_per_file", lambda n: _ops(_scan(files=(100, 100), scan={"io": {"input_bytes": n}})), 10**8, 10**8 + 1),
    ("cache_missed", lambda n: _cache(n, n), 10**7, 10**7 - 1),
    ("cache_missed", lambda n: _cache(10**8, n), 5 * 10**7, 5 * 10**7 - 1),
    ("small_requests", lambda n: {"storage": _requests(count=n, bytes=1000)}, 100, 99),
    ("small_requests", lambda n: {"storage": _requests(count=100, bytes=n)}, 100 * 2**17, 100 * 2**17 + 1),
])
def test_where_a_rule_starts(rule, part, just, not_quite):
    assert rule in _rules(_doc(**part(just))) and rule not in _rules(_doc(**part(not_quite)))


def test_every_rule_is_tested():
    speaking = test_a_rule_speaks_and_is_silent.pytestmark[0].args[1]
    assert {case[0] for case in speaking} == {r.__name__.strip("_") for r in rules._RULES}


def test_skew_of_a_stage_with_a_cut_task_list_uses_the_average_of_all_tasks():
    doc = _doc(**_split(*[400] + [10] * 60))
    assert len(doc["stages"][0]["task_list"]) == 50 and doc["cut"]
    f = next(f for f in findings(doc) if f["rule"] == "task_skew")
    assert "of 61 tasks" in f["text"] and "24x the average of 16 ms" in f["text"]


def test_exchanges_are_not_summed_up_when_operators_are_missing():
    doc = _doc(**_ops(_scan(), SEND, {**SEND, "id": "1.4"}))
    assert "exchange" in _rules(doc)
    assert "exchange" not in _rules({**doc, "cut": [{"what": "operators", "kept": 3, "total": 9}]})
    text = next(f["text"] for f in findings({**doc, "cut": [{"what": "workers", "kept": 2, "total": 9}]}) if f["rule"] == "exchange")
    assert text == "Sending and receiving data between stages took 30% of the scheduled time: 300 ms."   # bytes: not of all


def test_the_order_is_by_time_and_without_a_time_last():
    doc = _doc(**_phases(queued=500, running=490), **_ops(_scan(ms=600)), **_split(500, 500, failed_tasks=1))
    # 60% of the work in 49% of the wall time ranks below half of the wall time
    assert _rules(doc) == ["phase", "expensive_operator", "failed_tasks"]
    # failed tasks and spill are serious, also with little time or none: like a phase of 20%
    for ms, first in ((201, "phase"), (199, "failed_tasks")):
        assert _rules(_doc(**_phases(queued=ms, running=990 - ms), **_split(500, 500, failed_tasks=1)))[0] == first
    doc = _doc(**_phases(planning=250, running=740), **_ops(_scan(rows=FEW, ms=60), _join(ms=50, spilled_bytes=9)),
               **_split(500, 500, failed_tasks=1), spilled_bytes=9, storage=_requests())
    assert _rules(doc) == ["planning", "spill", "failed_tasks", "low_selectivity", "small_requests"]
    # not CPU time: true for most statements, so the last even with 90% of the work
    doc = _doc(**_work(cpu_ms=100), **_ops(_scan(rows=FEW, ms=60)), storage=_requests())
    assert _rules(doc) == ["low_selectivity", "small_requests", "off_cpu"]
    doc = _doc(**_phases(queued=150, running=840), **_ops(_scan(ms=600)))
    assert _rules(doc) == ["expensive_operator", "phase"]
    # blocked half of the lifetime of a stage that ran for a fifth of the wall time
    doc = _doc(**_phases(queued=150, running=840), **_ops(_scan(time=WAIT)), **_split(500, 500, start_ms=100, end_ms=300))
    assert _rules(doc) == ["phase", "scan_waited"]


def test_the_time_of_a_finding_says_whose_it_is():
    doc = _doc(**_split(900, 100), **_ops(_scan(rows=FEW, ms=600), _join(ms=300, spilled_bytes=9)), spilled_bytes=9)
    times = {f["rule"]: f["time"] for f in findings(doc)}
    assert times == {
        "task_skew": {"ms": 400, "kind": "scheduled", "share": 0.4, "of": "time.scheduled_ms", "what": "above the average task"},
        "expensive_operator": {"ms": 600, "kind": "scheduled", "share": 0.6, "of": "time.scheduled_ms", "what": None},
        "low_selectivity": {"ms": 600, "kind": "scheduled", "share": 0.6, "of": "time.scheduled_ms", "what": "the whole operator"},
        "spill": {"ms": 300, "kind": "scheduled", "share": 0.3, "of": "time.scheduled_ms",
                  "what": "the whole operator that spilled the most"}}


def test_one_failed_task_is_one():
    texts = [findings(_doc(**_split(500, 500, failed_tasks=n)))[0]["text"] for n in (1, 2)]
    assert texts == ["1 task failed and was repeated or ended the query.",
                     "2 tasks failed and were repeated or ended the query."]


def test_a_rule_gives_its_most_expensive_cases_only():
    doc = _doc(**_ops(*({**_join((10**5, 10**7), ms=ms), "id": f"1.{ms}"} for ms in (60, 100, 70, 90, 80))))
    assert [f["operator"] for f in findings(doc) if f["rule"] == "join_growth"] == ["1.100", "1.90", "1.80"]


def _value(doc, path: str):
    """The field of a document that a finding names, e.g. `stages[3].task_list[w1].rows_in`."""
    for name, _, key in re.findall(r"(\w+)(\[([^\]]*)\])?", path):
        doc = doc[name]
        if key:
            doc = next(x for x in doc if key in (x.get("id"), x.get("worker"), x.get("name")))
    return doc


@pytest.mark.parametrize("version", ["405", "484"])
def test_findings_of_real_profiles(version):
    doc = _trino(version)
    before, found = copy.deepcopy(doc), findings(doc)
    assert doc == before and {"off_cpu", "planning"} <= {f["rule"] for f in found}
    for f in found:
        assert set(f) == {"rule", "text", "time", "stage", "operator", "numbers"}
        assert f["numbers"] and all(_value(doc, path) == v for path, v in f["numbers"].items())
        assert f["time"]["ms"] / _value(doc, f["time"]["of"]) == pytest.approx(f["time"]["share"], abs=1e-3)
    assert not {"reading", "failed_tasks", "spill", "small_requests", "estimate"} & {f["rule"] for f in found}


def test_a_profile_with_nearly_nothing_reported_has_no_findings():
    assert findings(queryprofile.finish({"wall_ms": 5000}, "acme")) == []
    assert findings(queryprofile.finish({"wall_ms": 0, "phases_ms": {"queued": 50}}, "acme")) == []


def _nulls(node, path=()):
    """Every place of a document that can be null."""
    for key, value in node.items() if isinstance(node, dict) else enumerate(node):
        if isinstance(value, (dict, list)):
            yield from _nulls(value, (*path, key))
        yield (*path, key)


def test_no_rule_breaks_on_a_null():
    doc = _doc(**_ops(_scan(files=(500, 500), rows=FEW, estimated_rows_out=1, time=WAIT), _join((10**5, 10**7)), BUILD, SEND),
               **_split(900, 50, 50), storage=_requests(throttled=1), spilled_bytes=5)
    assert len(_rules(doc)) > 6
    tried = 0
    for path in list(_nulls(doc)):
        changed = copy.deepcopy(doc)
        *up, last = path
        node = changed
        for key in up:
            node = node[key]
        node[last] = None
        try:
            queryprofile._check_schema(changed)
        except queryprofile.InvalidProfile:
            continue   # never null
        tried += 1
        assert all("None" not in f["text"] for f in findings(changed)), path
    assert tried > 80


def test_a_changed_rule_deploys_the_site():
    flow = yaml.safe_load((Path(__file__).parents[1] / ".github" / "workflows" / "site.yml").read_text())
    paths = flow[True]["push"]["paths"]   # YAML 1.1 reads the key `on` as true
    # they are computed when the site is built, not stored with the run
    assert {"src/ldbench/site.py", "src/ldbench/findings.py", "src/ldbench/queryprofile.py"} <= set(paths)
