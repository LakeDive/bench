"""`ldbench gate`: which result files pass, fail or cannot be judged."""

import copy
import json
import subprocess
import sys
from dataclasses import replace

import pytest
from click.testing import CliRunner

from ldbench import gate, machine, masking, profiles, runconfig, runner, stack
from ldbench.cli import main
from ldbench.engines.base import ResolvedTarget
from ldbench.engines.trino import target as trino_target

SLOW = [1300, 1310, 1290, 1305, 1295, 1302]
FAST = [1000, 1010, 990, 1005, 995, 1002]


def query(config, qid="q01", wall=FAST, cpu=None, read=5e6, status="ok", rows=1, fingerprint="f", validation="match",
          **stats):
    """One query record, shaped like runner.QueryRecord.as_dict()."""
    executions = [{"round": 0, "rep": 0, "warmup": True, "ok": True, "wall_ms": 9e9, "stats": {"total_cpu_ms": 9e9}}]
    for i, w in enumerate(wall):
        s = {"total_cpu_ms": (cpu or wall)[i], "physical_input_bytes": read, **stats}
        executions.append({"round": i // 3, "rep": i % 3, "warmup": False, "ok": True, "wall_ms": w,
                           "stats": {k: v for k, v in s.items() if v is not None}})
    error = "boom | `x` @someone" if status == "error" else None
    return {"config_id": config, "query": qid, "status": status, "error": error, "summary": {},
            "executions": executions, "validation": {"status": validation},
            "result": {"rows": rows, "fingerprint": fingerprint}}


def result(*queries, configs=("base/default", "change/default"), rounds=2, repetitions=3, planned=None, bench="tpch"):
    configurations = []
    for cid in configs:
        target, variant, *layout = cid.split("/")
        configurations.append({"id": cid, "target": target, "variant": variant, "layout": layout[0] if layout else "l",
                               "access_control": variant if variant.startswith("opa") else None,
                               "image": f"img:{target}", "source": {"commit": target}})
    return {"run_id": "r1", "name": "n", "benchmark": {"name": bench, "scale_factor": "1"},
            "settings": {"rounds": rounds, "repetitions": repetitions,
                         "queries": planned or list(dict.fromkeys(q["query"] for q in queries))},
            "run_config": {"kind": "manual"}, "configurations": configurations, "queries": list(queries)}


def judge(r, baseline=None, **kw):
    return gate.evaluate(r, baseline, **kw)


def found(g, status):
    return [(f["query"], f["change"], f["check"]) for f in g["findings"] if f["status"] == status]


# ---------------------------------------------------------------- limits
def test_same_build_passes_and_slower_fails():
    assert judge(result(query("base/default"), query("change/default")))["exit_code"] == 0
    g = judge(result(query("base/default"), query("change/default", wall=SLOW)))
    assert g["exit_code"] == 1
    assert found(g, "regression") == [("q01", "change/default", "wall"), ("q01", "change/default", "cpu")]
    assert judge(result(query("base/default", wall=SLOW), query("change/default")))["exit_code"] == 0   # faster


@pytest.mark.parametrize(("base", "change", "status"), [
    ([1000] * 6, [1190] * 6, "ok"),              # certain, but under 20%
    ([300] * 6, [390] * 6, "small"),             # 30%, but less than 100 ms
    ([5, 5, 5, 5, 5, 95], [5, 5, 95, 95, 95, 5], "ok"),   # the same within the noise
    ([1000] * 6, [1050] * 6, "ok"),
    ([1000] * 6, [1250] * 6, "regression"),
    ([1000, 900, 1500, 1000, 1000, 1500], [1000, 900, 1500, 1500, 1500, 1000], "noisy"),
    ([0] * 6, [50] * 6, "small"),
    ([0] * 6, [500] * 6, "regression"),          # no ratio to nothing, still more
    ([0, 0, 0, 0, 0, 900], [0, 0, 500, 500, 500, 500], "noisy"),
    ([0] * 6, [0] * 6, "ok"),
])
def test_limit_and_minimum_and_interval(base, change, status):
    assert gate.compare(gate.CHECKS[0], base, change)["status"] == status


def test_every_check_has_its_own_limit():
    r = result(query("base/default", storage_requests=100), query("change/default", read=9e6, storage_requests=200))
    assert found(judge(r), "regression") == [("q01", "change/default", "requests"), ("q01", "change/default", "bytes")]
    loose = gate.checks_with({"bytes": "100%"}, {"requests": "1000"})
    assert judge(r, checks=loose)["exit_code"] == 0


def test_a_large_increase_under_the_minimum_is_listed():
    g = judge(result(query("base/default", wall=[5] * 6), query("change/default", wall=[95] * 6)))
    assert g["exit_code"] == 0 and found(g, "small")[0] == ("q01", "change/default", "wall")
    assert "less than the minimum change:\n- q01 change/default: wall time" in gate.text(g)


@pytest.mark.parametrize("bad", ["0.1", "10", "-5%", "x%", "", "9" * 400 + "%"])
def test_percent_needs_a_sign(bad):
    with pytest.raises(gate.GateError):
        gate.parse_percent(bad)


def test_amounts():
    assert gate.parse_percent("12.5%") == 0.125
    assert (gate.parse_amount("1.5s", "time"), gate.parse_amount("2 MB", "bytes")) == (1500, 2e6)
    for text, kind in (("5", "time"), ("5ms", "bytes"), ("5MB", "count")):
        with pytest.raises(gate.GateError):
            gate.parse_amount(text, kind)


# ---------------------------------------------------------------- unknown is not a pass
@pytest.mark.parametrize("n", [0, 1, 2])
def test_fewer_than_three_samples_cannot_tell(n):
    g = judge(result(query("base/default"), query("change/default", wall=SLOW[:n]), repetitions=1, rounds=1))
    assert (g["exit_code"], g["queries_compared"]) == (2, 0)


def test_metric_nobody_reports_is_listed_and_a_limit_for_it_cannot_be_judged():
    r = result(query("base/default"), query("change/default"))
    assert (judge(r)["exit_code"], judge(r)["not_checked"]) == (0, ["engine_cpu", "requests"])
    assert "storage requests" in gate.text(judge(r))
    assert "engine CPU time" in gate.text(judge(r))
    assert judge(r, required=["requests"])["exit_code"] == 2
    assert judge(r, required=["engine_cpu"])["exit_code"] == 2


def test_requests_counted_in_a_pass_of_their_own_are_not_called_missing():
    r = result(query("base/default"), query("change/default"))
    assert "do not report it: engine CPU time, storage requests" in gate.text(judge(r))
    for nothing in (None, [], {"configurations": []}, {"configurations": {"base/default": {"error": "no start"}}},
                    *({"configurations": {"base/default": {"queries": q}}} for q in ({"q01": {"error": "boom"}}, {"q01": None}, ["q01"]))):
        assert "do not report it: engine CPU time, storage requests" in gate.text(judge({**r, "storage_requests": nothing}))
    requests = {"storage": {"source": "proxy", "requests": []}}
    g = judge({**r, "storage_requests": {"configurations": {"base/default": {"queries": {"q01": requests}}}}})
    assert (g["exit_code"], g["not_checked"], g["storage_requests_counted"]) == (0, ["engine_cpu", "requests"], True)
    assert "do not report it: engine CPU time." in gate.text(g) and "counted them in one execution per query" in gate.text(g)
    g = judge({**r, "storage_requests": {"configurations": {"base/default": {"queries": {"q01": requests}}}}}, required=["requests"])
    assert g["exit_code"] == 2 and "a limit is set" in gate.text(g) and "one execution per query" in g["findings"][-1]["reason"]


def test_simulated_storage_is_named():
    r = result(query("base/default"), query("change/default", wall=SLOW))
    assert "simulated" not in gate.text(judge(r)) and judge(r)["simulated_storage_delay"] is None
    r["settings"]["storage"] = {"simulated": True, "delay": "s3-standard\n::error::x`"}
    g = judge(r)
    assert g["exit_code"] == 1 and "a proxy simulated the storage delay s3-standard ::error::x`." in gate.text(g)
    assert "`s3-standard ::error::x'`" in gate.markdown(g) and json.loads(json.dumps(g)) == g
    r["settings"]["storage"] = "odd"
    assert judge(r)["simulated_storage_delay"] is None


def test_metric_missing_on_one_side_or_for_one_query():
    one_side = judge(result(query("base/default"), query("change/default", read=None)))
    assert (one_side["exit_code"], found(one_side, "unknown")) == (2, [("q01", "change/default", "bytes")])
    one_query = judge(result(query("base/default"), query("change/default"), query("base/default", "q02", read=None),
                             query("change/default", "q02", read=None)))
    assert (one_query["exit_code"], found(one_query, "unknown")) == (2, [("q02", "change/default", "bytes")])


def test_metric_reported_for_some_runs_only():
    r = result(query("base/default"), query("change/default", cpu=[1000] * 3 + [9000] * 3))
    for e in r["queries"][1]["executions"][-3:]:
        del e["stats"]["total_cpu_ms"]
    assert (judge(r)["exit_code"], found(judge(r), "unknown")) == (2, [("q01", "change/default", "cpu")])
    for e in r["queries"][1]["executions"][1:4]:
        e["stats"]["total_cpu_ms"] = 5000
    assert judge(r)["exit_code"] == 1     # what is there is over the limit


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, "1", True])
@pytest.mark.parametrize("side", [0, 1])
def test_values_that_are_no_numbers_cannot_tell(tmp_path, bad, side):
    r = result(query("base/default"), query("change/default"))
    r["queries"][side]["executions"][3]["wall_ms"] = bad
    assert run_cli(tmp_path, r).exit_code == 2
    assert found(judge(r), "unknown")[0] == ("q01", "change/default", "wall")


@pytest.mark.parametrize("settings", [{}, {"rounds": 2}, {"repetitions": 3}, {"rounds": 0, "repetitions": 3},
                                      {"rounds": None, "repetitions": 3}, {"rounds": "2", "repetitions": 3}])
def test_unknown_number_of_planned_runs_cannot_tell(settings):
    r = result(query("base/default"), query("change/default", wall=FAST[:4]))
    r["settings"] = settings
    g = judge(r)
    assert g["exit_code"] == 2 and "planned" in g["findings"][0]["reason"]


def test_query_on_one_side_only():
    for only in ("base/default", "change/default"):
        g = judge(result(query("base/default"), query("change/default"), query(only, "q02")))
        assert (g["exit_code"], found(g, "unknown")) == (2, [("q02", "change/default", None)])


def test_planned_query_without_a_record():
    g = judge(result(query("base/default"), query("change/default"), planned=["q01", "q02"]))
    assert (g["exit_code"], found(g, "unknown")) == (2, [("q02", "change/default", None)])


def test_interrupted_round():
    g = judge(result(query("base/default"), query("change/default", wall=FAST[:3])))
    assert (g["exit_code"], g["queries_compared"]) == (2, 1)
    # a regression that shows anyway stays one
    assert judge(result(query("base/default"), query("change/default", wall=SLOW[:3])))["exit_code"] == 1


# ---------------------------------------------------------------- errors and wrong results
@pytest.mark.parametrize(("base", "change", "code"), [
    ("ok", "error", 1), ("error", "error", 0), ("error", "ok", 0),
    ("ok", "wrong_result", 1), ("error", "wrong_result", 1), ("wrong_result", "wrong_result", 1),
    ("wrong_result", "ok", 0),
])
def test_failed_queries(base, change, code):
    g = judge(result(query("base/default"), query("change/default"),
                     query("base/default", "q02", status=base), query("change/default", "q02", status=change)))
    assert g["exit_code"] == code
    if code == 0:   # listed, not silent
        assert found(g, "note") == [("q02", "change/default", None)]


def test_queries_that_were_not_compared_are_in_the_headline():
    def run(good, failing):
        qs = [query(c, f"q{i}", status="ok" if i < good else "error") for i in range(good + failing)
              for c in ("base/default", "change/default")]
        g = judge(result(*qs))
        return g["exit_code"], gate.text(g).splitlines()[0]
    assert run(3, 0) == (0, "gate: pass")
    assert run(3, 3) == (0, "gate: pass, 3 not compared")
    assert run(3, 4) == (2, "gate: can't tell (1), 4 not compared")


def test_unknown_query_status_cannot_tell():
    for statuses in (("skipped", "skipped"), ("skipped", "ok"), ("ok", "skipped")):
        qs = [query(c, "q02", status=s) for c, s in zip(("base/default", "change/default"), statuses)]
        assert judge(result(query("base/default"), query("change/default"), *qs))["exit_code"] == 2


def test_nothing_compared_is_not_a_pass():
    g = judge(result(query("base/default", status="error"), query("change/default", status="error")))
    assert g["exit_code"] == 2


def test_no_result_recorded_cannot_tell():
    for side in (0, 1):
        r = result(*(query(c, validation="no-reference") for c in ("base/default", "change/default")))
        r["queries"][side]["result"] = None
        assert judge(r)["exit_code"] == 2 and "no result recorded" in gate.text(judge(r))


def test_wrong_result_without_a_reference_answer():
    def run(**kw):
        return judge(result(query("base/default", validation="no-reference", rows=2),
                            query("change/default", validation="no-reference", **kw)))
    assert run(rows=0, fingerprint="g")["exit_code"] == 1
    ties = run(rows=2, fingerprint="g")
    assert (ties["exit_code"], len(found(ties, "note"))) == (0, 1)
    assert found(run(rows=2), "note") == []


def answers(base, change, sql="SELECT 1", **stored):
    """Verdict on two results without an official answer."""
    a, b = (query(c, validation="no-reference", rows=len(d), fingerprint=c) for c, d in
            (("base/default", base), ("change/default", change)))
    for q, data in ((a, base), (b, change)):
        q["sql"] = sql
        q["result"]["data"] = data
        q["result"].update(stored)
    g = judge(result(a, b))
    return g["exit_code"], [f["reason"] for f in g["findings"] if f["status"] in ("regression", "note")]


@pytest.mark.parametrize(("base", "change"), [
    ([[100.0]], [[7.0]]), ([[20_000_000.0]], [[20_000_001.0]]), ([[1]], [[2]]), ([[2.5]], [[2.6]]), ([["a"]], [["b"]]),
    ([[None]], [[0.0]]), ([[None]], [["None"]]), ([[True]], [[False]]), ([[1.5]], [[float("nan")]]),
    ([["a", 1.0], ["b", 2.0]], [["a", 2.0], ["b", 1.0]]), ([["a"], ["a"], ["b"]], [["a"], ["b"], ["b"]]),
    ([["a", 1.5]], [["a"]]), ([[1.5], [1.5], [3.5]], [[1.5], [3.5], [3.5]]),
    ([[2.5e18]], [[2.500001e18]]), ([[2.0**53 - 1]], [[2.0**53 - 2]]),
    # integers may be kept as integers
    ([[20_000_000]], [[20_000_001]]), ([[2**53 + 1]], [[2**53]]), ([[8]], [[9.0]]), ([[2**60]], [[2.0**61]]),
    ([[1, 2**60 + 1]], [[1, 2**60 + 2]]), ([[[1, 2]]], [[[1, 3]]]), ([[{"map": [["a", 1]]}]], [[{"map": [["a", 2]]}]]),
    ([[[1.5]]], [[[1.7]]]), ([["{}"]], [[1.5]]), ([[8, 1.5]], [[9, 1.5]]),
])
def test_other_values_without_a_limit_are_a_wrong_result(base, change):
    code, reasons = answers(base, change)
    assert code == 1 and "other values" in reasons[0]
    for cut in ("SELECT x FROM t ORDER BY y LIMIT 1", "SELECT 1 fetch first 10 rows only"):
        code, reasons = answers(base, change, cut)
        assert code == 0 and "check the query" in reasons[0]
    assert answers(base, change, None)[0] == 2     # cannot say whether a LIMIT explains it
    for no_cut in ("SELECT 1 -- LIMIT 10", "SELECT 'limit 10' /* limit 10 */", "SELECT 1 LIMIT ALL"):
        assert answers(base, change, no_cut)[0] == 1


@pytest.mark.parametrize(("base", "change"), [
    ([["b", 2.0], ["a", 1.0]], [["a", 1.0], ["b", 2.0]]), ([[1e12 + 0.5]], [[1e12 + 0.75]]), ([[1]], [[1.0]]),
    ([[1.049, "x"], [1.051, "x"]], [[1.052, "x"], [1.048, "x"]]), ([[float("nan"), 1.5]], [[float("nan"), 1.5]]),
    ([[8]], [[8.0]]), ([[2**60 + 1, 2.5e18]], [[2**60 + 1, 2.5e18 + 512]]), ([[8], [1.5]], [[8.0], [1.505]]),
    ([[[1, 2.5]]], [[[1, 2.5000001]]]), ([[{"map": [["a", 0.1 + 0.2]]}]], [[{"map": [["a", 0.3]]}]]),
    ([["a", 1.5], [2.0]], [["a", 1.5000001], [2.0]]),          # two statements
    ([[2.513100748937735e18]], [[2.5131007489380163e18]]),     # AVG(UserID) of one build in two runs
])
def test_the_same_values(base, change):
    assert answers(base, change) == (0, [])


@pytest.mark.parametrize(("sql", "code"), [
    ("SELECT x FROM t LIMIT 3", 1), ("SELECT x FROM t\nLIMIT 3 ; -- LIMIT 1", 1),          # two rows: nothing was cut
    ("SELECT x FROM t LIMIT 2", 0), ("SELECT x FROM t LIMIT 1", 0),                       # it may have been
    ("SELECT x FROM (SELECT * FROM t LIMIT 3)", 0), ("SELECT x FROM (SELECT * FROM t LIMIT 3) LIMIT 3", 0),
    ("SELECT x FROM t LIMIT 3; SELECT x FROM t", 0), ("SELECT x FROM t OFFSET 1 LIMIT 3", 0),
    ("SELECT x FROM t FETCH FIRST 3 ROWS ONLY", 0),
])
def test_a_limit_that_was_not_reached_explains_nothing(sql, code):
    assert answers([["a"], ["b"]], [["a"], ["c"]], sql)[0] == code


def test_a_large_integer_against_a_rounded_float_cannot_be_told():
    for change in ([[2.0**60]], [[2**60 + 1.0]]):
        code, reasons = answers([[2**60 + 1]], change)
        assert code == 0 and "too close" in reasons[0]


def test_large_integers_with_one_fingerprint():
    """The fingerprint rounds integers from 2^53 on; the rows, or the hash of results too large to keep, do not."""
    assert answers([[2**60]], [[2**60 + 1]], fingerprint="f")[0] == 1
    assert answers([[1]], [[1]], rows=2000, fingerprint="f") == (0, [])
    assert answers([[1]], [[1]], rows=2000, exact="e") == (0, [])
    a, b = (query(c, validation="no-reference", rows=2000, fingerprint="f") for c in ("base/default", "change/default"))
    a["result"]["exact"], b["result"]["exact"] = "e1", "e2"
    assert found(judge(result(a, b)), "note")


@pytest.mark.parametrize(("change", "agreement", "code", "listed"), [
    ("2020-01-01", None, 0, 0),                          # a timestamp at midnight of one is a date of the other
    ("2020-01-02", None, 1, 1),
    ("2020-01-02", ("base/default", "match"), 0, 0),      # the run compared all rows, also those it did not store
    ("2020-01-01", ("base/default", "mismatch"), 1, 1),
    ("2020-01-01", ("base/default", "not-compared"), 0, 1),
    ("2020-01-02", ("other/default", "match"), 1, 1),     # with another configuration than the baseline
])
def test_two_engines_are_compared_by_the_rules_of_the_run(change, agreement, code, listed):
    a, b = (query(c, validation="no-reference", fingerprint=c) for c in ("base/default", "change/default"))
    a["sql"] = b["sql"] = "SELECT 1"
    a["result"]["data"], b["result"]["data"] = [["2020-01-01T00:00:00"]], [[change]]
    if agreement:
        b["result"]["agreement"] = dict(zip(("with", "status"), agreement))
    r = result(a, b)
    r["configurations"][0]["engine"], r["configurations"][1]["engine"] = "trino", "acme"
    g = judge(r)
    assert g["exit_code"] == code and sum(f["status"] in ("regression", "note") for f in g["findings"]) == listed
    r["configurations"][1]["engine"] = "trino"
    assert judge(r)["exit_code"] == 1   # within one engine a date is not a timestamp


def test_rows_that_were_not_stored_are_listed():
    code, reasons = answers([[1.0]], [[2.0]], rows=2000)
    assert code == 0 and "not stored" in reasons[0]
    code, reasons = answers([[1.0]], [[2.0]], rows=2000, fingerprint=None)   # nothing to compare is not "the same"
    assert code == 0 and "not stored" in reasons[0]


def test_rows_that_differ_in_order_or_rounding_are_the_same():
    a, b = (query(c, validation="no-reference", rows=2, fingerprint=c) for c in ("base/default", "change/default"))
    a["result"]["data"] = [["x", 1.0], [None, 2.004]]
    b["result"]["data"] = [[None, 2.006], ["x", 1.0]]
    assert found(judge(result(a, b)), "note") == []


# ---------------------------------------------------------------- configurations
def test_start_errors():
    r = result(query("base/default"), query("change/default"))
    failed = {"id": "change/default", "target": "change", "variant": "default", "layout": "l", "start_error": "no"}
    assert judge({**r, "configurations": [r["configurations"][0], failed]})["exit_code"] == 1
    failed = {**failed, "id": "base/default", "target": "base"}
    assert judge({**r, "configurations": [failed, r["configurations"][1]]})["exit_code"] == 2


def test_targets_are_compared_in_the_same_variant_and_layout():
    ids = [f"{t}/{v}/{lay}" for t in ("base", "a", "b") for v in ("x", "y") for lay in ("l1", "l2")]
    r = result(*(query(i, wall=SLOW if "/y/" in i else FAST) for i in ids), configs=ids)
    assert (judge(r)["exit_code"], judge(r)["queries_compared"]) == (0, 8)
    r = result(*(query(i, wall=SLOW if i == "b/y/l2" else FAST) for i in ids), configs=ids)
    assert {f[1] for f in found(judge(r), "regression")} == {"b/y/l2"}
    # a configuration as baseline: everything against it
    r = result(query("t/x"), query("t/y", wall=SLOW), configs=("t/x", "t/y"))
    assert judge(r, "t/x")["exit_code"] == 1
    with pytest.raises(gate.GateError, match="t/x, t/y"):
        judge(r)
    for name in ("nope", ""):
        with pytest.raises(gate.GateError, match="no target or configuration"):
            judge(r, name)


def test_regression_wins_over_cannot_tell():
    g = judge(result(query("base/default"), query("change/default", wall=SLOW), query("base/default", "q02")))
    assert found(g, "unknown") and g["exit_code"] == 1


def test_queries_that_need_access_control():
    ids = ("base/none", "base/opa", "change/none", "change/opa")
    qs = [query(i, bench_q) for i in ids for bench_q in ("j05", "j05_exists") if bench_q == "j05" or i.endswith("opa")]
    r = result(*qs, configs=ids, bench="logistics")
    assert judge(r)["exit_code"] == 0 and judge(r)["queries_compared"] == 3
    # against one configuration without access control: said, not guessed; the filtered rows are not wrong results
    r["queries"][-2]["result"] = {"rows": 0, "fingerprint": "filtered"}
    r["queries"][-2]["validation"] = {"status": "no-reference"}
    g = judge(r, "base/none")
    assert g["exit_code"] == 0 and ("j05_exists", "change/opa", None) in found(g, "note")


def test_the_benchmark_name_is_not_used_as_a_path(tmp_path, monkeypatch):
    monkeypatch.setattr(gate.benchmarks, "load", lambda name: pytest.fail(f"loaded {name}"))
    assert judge(result(query("base/default"), query("change/default"), bench=str(tmp_path)))["exit_code"] == 0


# ---------------------------------------------------------------- command
def run_cli(tmp_path, r, *args):
    p = tmp_path / "result.json"
    p.write_text(r if isinstance(r, str) else json.dumps(r))
    return CliRunner().invoke(main, ["gate", str(p), *args])


def test_exit_codes_and_outputs(tmp_path):
    ok = result(query("base/default"), query("change/default"))
    assert run_cli(tmp_path, ok, "--baseline", "base").exit_code == 0
    bad = result(query("base/default"), query("change/default", status="error"))
    bad["queries"][1]["query"] = bad["queries"][0]["query"] = "q01 | @team"
    bad["settings"]["queries"] = ["q01 | @team"]
    md, js = tmp_path / "o" / "gate.md", tmp_path / "o" / "gate.json"
    res = run_cli(tmp_path, bad, "--markdown", str(md), "--json", str(js))
    assert res.exit_code == 1 and res.stdout.startswith("gate: regression (1)")
    assert "| `q01 \\| @team` | `change/default` | `new error: boom \\| 'x' @someone` |  |" in md.read_text()
    out = json.loads(js.read_text())
    assert (out["verdict"], out["exit_code"], out["findings"][0]["status"]) == ("regression", 1, "regression")


@pytest.mark.parametrize("bad", ["", "[]", "{}", '{"configurations": [], "queries": []}', '{"run_config": {"kind": "load"}}',
                                 '{"configurations": [{}], "queries": [{}]}'])
def test_unusable_input_exits_with_2(tmp_path, bad):
    assert run_cli(tmp_path, bad).exit_code == 2


EVIL = "::error::x\r\n::error::y\x1b[31m\u2028##[error]z\x9b"


def is_clean(output):
    assert not {c for c in output if ord(c) < 32 or 0x7f <= ord(c) < 0xa0 or c == "\u2028"} - {"\n"}
    assert "##[" not in output
    assert not [line for line in output.splitlines() if line.strip().startswith("::")]
    return True


def test_names_cannot_add_lines_or_commands_to_a_log(tmp_path):
    configs = (f"{EVIL}/default", f"{EVIL}2/default")
    r = result(query(configs[0], EVIL), query(configs[1], EVIL, status="error"), configs=configs)
    r["queries"][1]["error"] = EVIL
    r["name"] = r["run_id"] = EVIL
    res = run_cli(tmp_path, r, "--markdown", str(tmp_path / "x.md"))
    assert res.exit_code == 1 and res.stdout.count("\n") == 6 and is_clean(res.stdout)
    assert is_clean((tmp_path / "x.md").read_text())
    res = run_cli(tmp_path, {**r, "configurations": r["configurations"][:1]})
    assert res.exit_code == 2 and res.stderr.count("\n") == 1 and is_clean(res.stderr)


@pytest.mark.parametrize("kind", ["load", "replay"])
def test_load_and_replay_are_refused(tmp_path, kind):
    r = result(query("base/default"), query("change/default"))
    r["run_config"]["kind"] = kind
    res = run_cli(tmp_path, r)
    assert res.exit_code == 2 and "not gated" in res.stderr


def test_other_refusals_exit_with_2(tmp_path):
    ok = result(query("base/default"), query("change/default"))
    two = CliRunner().invoke(main, ["gate", str(tmp_path), str(tmp_path)])
    assert two.exit_code == 2 and "same run" in two.stderr
    assert CliRunner().invoke(main, ["gate", str(tmp_path / "missing.json")]).exit_code == 2
    assert CliRunner().invoke(main, ["gate", str(tmp_path)]).exit_code == 2          # no result.json: killed run
    assert run_cli(tmp_path, ok, "--max-slowdown", "0.1").exit_code == 2
    assert run_cli(tmp_path, ok, "--max-requests-increase", "5%").exit_code == 2     # nobody reports requests


# ---------------------------------------------------------------- --confirm
DESCRIBE = machine.describe
SOURCES = {"base": "483", "change": "github:acme/trino@fix"}


class FakeEngine:
    moved = None     # a target whose tag now is another build
    resolved: list = []   # noqa: RUF012 - every resolve: a build or a pull

    def resolve(self, spec):
        self.resolved.append(spec)
        name = next(n for n, s in SOURCES.items() if s == spec)
        image = "img:moved" if name == self.moved else f"img:{name}"
        return ResolvedTarget("trino", spec, image, "1", 1, {"commit": name})


@pytest.fixture
def rerun(monkeypatch, tmp_path):
    """A slow q01, a fast q02, and a runner whose next result the test chooses."""
    first = result(query("base/default"), query("change/default", wall=SLOW), query("base/default", "q02"),
                   query("change/default", "q02"))
    first["run_config"] = {"benchmark": "tpch", "scale_factor": 1, "queries": "all", "match": "x", "repetitions": 3,
                           "rounds": 2, "cluster": {"type": "docker"},
                           "targets": [{"name": n, "source": s} for n, s in SOURCES.items()]}
    monkeypatch.setattr(FakeEngine, "resolved", [])
    monkeypatch.setattr(runner, "get_engine", lambda name: FakeEngine())
    monkeypatch.setattr(trino_target, "source_of", lambda spec: {"commit": "change"})
    monkeypatch.setattr(machine, "describe", lambda *a, **kw: {"fingerprint": "m"})
    first["machine"] = {"fingerprint": "m"}
    calls = []

    def go(second, first=first):
        def run_benchmark(cfg, output):
            calls.append(cfg)
            if isinstance(second, BaseException):
                raise second
            path = output / "r2" / "result.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(second))
            return path

        monkeypatch.setattr(runner, "run_benchmark", run_benchmark)
        monkeypatch.setattr("ldbench.report.write_report", lambda *a, **k: {})
        return gate.confirm(first, gate.evaluate(first), gate.CHECKS, tmp_path / "confirm")

    go.first, go.calls = first, calls
    return go


def test_confirm_keeps_only_what_fails_again(rerun):
    g = rerun(result(query("base/default"), query("change/default", wall=SLOW)))
    assert g["exit_code"] == 1 and rerun.calls[0].queries == ["q01"]
    assert (rerun.calls[0].rounds, rerun.calls[0].repetitions) == (2, 3)
    g = rerun(result(query("base/default"), query("change/default")))
    assert (g["exit_code"], found(g, "regression")) == (0, [])
    assert "but not in the re-run" in gate.text(g) and "see confirm/r2" in gate.text(g)
    assert "only in the re-run" not in json.dumps(g)
    # only the CPU time is up again
    g = rerun(result(query("base/default"), query("change/default", cpu=SLOW)))
    assert found(g, "regression") == [("q01", "change/default", "cpu")]


def test_confirm_with_nothing_to_confirm_does_not_run(rerun):
    first = result(query("base/default"), query("change/default", status="error"))
    assert rerun(RuntimeError("must not run"), first)["exit_code"] == 1
    assert rerun.calls == []


NOISY = [1000, 900, 1500, 1500, 1500, 1000]


def test_confirm_with_a_noisy_rerun_cannot_tell(rerun):
    second = result(query("base/default", wall=[1000, 900, 1500, 1000, 1000, 1500]), query("change/default", wall=NOISY))
    g = rerun(second)
    assert g["exit_code"] == 2 and "over the limit again, but within the noise" in gate.text(g)


def test_confirm_shows_what_only_the_rerun_found(rerun):
    first = result(query("base/default"), query("change/default", wall=SLOW, cpu=FAST))
    first.update(run_config=rerun.first["run_config"], machine=rerun.first["machine"])
    # another check is over the limit now: not twice the same, but not cleared either
    g = rerun(result(query("base/default"), query("change/default", read=9e6)), first)
    assert (g["exit_code"], found(g, "unknown")) == (2, [("q01", "change/default", "bytes")])
    assert "only in the re-run: more bytes read" in gate.text(g)
    # other rows and a wrong result count at once
    a, b = (query(c, validation="no-reference", fingerprint=c) for c in ("base/default", "change/default"))
    g = rerun(result(a, b), first)
    assert g["exit_code"] == 0 and "only in the re-run: returns other rows" in gate.text(g)
    b["result"]["rows"] = 5
    assert rerun(result(a, b), first)["exit_code"] == 1


def test_confirm_judges_every_query_on_its_own(rerun):
    def run(q01, q02):
        return result(query("base/default"), query("change/default", wall=q01, cpu=FAST), query("base/default", "q02"),
                      query("change/default", "q02", wall=q02, cpu=FAST))
    first = run(SLOW, SLOW)
    first.update(run_config=rerun.first["run_config"], machine=rerun.first["machine"])
    for second, slow in ((run(FAST, SLOW), "q02"), (run(SLOW, FAST), "q01")):
        assert found(rerun(second, first), "regression") == [(slow, "change/default", "wall")]


def three(slow):
    configs = ("base/default", "a/default", "b/default")
    return result(*(query(c, wall=SLOW if c in slow else FAST) for c in configs), configs=configs)


def test_confirm_with_three_targets(rerun, monkeypatch):
    monkeypatch.setitem(SOURCES, "a", "481")
    monkeypatch.setitem(SOURCES, "b", "482")
    first = three({"a/default"})
    targets = [{"name": n, "source": SOURCES[n]} for n in ("base", "a", "b")]
    first.update(run_config={**rerun.first["run_config"], "targets": targets}, machine=rerun.first["machine"])
    # the re-run of another target says nothing about this one
    g = rerun(three({"b/default"}), first)
    assert (g["exit_code"], found(g, "regression")) == (0, [])
    assert {f[1] for f in found(g, "note")} == {"a/default", "b/default"}
    assert "only in the re-run: more wall time" in gate.text(g)
    g = rerun(three({"a/default", "b/default"}), first)
    assert {f[1] for f in found(g, "regression")} == {"a/default"}


def test_confirm_checks_the_builds_that_were_measured_again(rerun):
    second = result(query("base/default"), query("change/default"))
    second["configurations"][1]["source"]["commit"] = "newer"
    g = rerun(second)
    assert g["exit_code"] == 2 and "another build of change" in g["confirm"]["error"]


def test_confirm_interrupted_by_the_user_cannot_tell(rerun):
    g = rerun(KeyboardInterrupt())
    assert (g["exit_code"], g["confirm"]["error"]) == (2, "KeyboardInterrupt")


def test_confirm_needs_targets_that_started(rerun):
    first = copy.deepcopy(rerun.first)
    first["run_config"]["targets"].append({"name": "third", "source": "482"})
    g = rerun(RuntimeError("must not run"), first)
    assert (g["exit_code"], FakeEngine.resolved) == (2, []) and "third did not start" in g["confirm"]["error"]


def test_confirm_that_cannot_tell(rerun):
    few = result(query("base/default"), query("change/default", wall=FAST[:2]))
    interrupted = result(query("base/default"), query("change/default", wall=FAST[:3]))
    for second in (RuntimeError("dataset is not built"), few, interrupted, result(query("base/default"))):
        g = rerun(second)
        assert g["exit_code"] == 2 and "but not in the re-run" not in gate.text(g)
    assert rerun(result(query("base/default"), query("change/default", status="error")))["exit_code"] == 1


@pytest.mark.parametrize("change", [
    {"run_config": None},
    {"run_config": {"targets": []}},
    {"machine": {"fingerprint": "other"}},
    {"cluster": {"type": "command", "deploy": "touch /tmp/x"}},
    {"cluster": {"type": "external"}},
    {"target_cluster": {"type": "command", "deploy": "touch /tmp/x"}},
])
def test_confirm_refuses_an_unsafe_rerun(rerun, change):
    first = copy.deepcopy(rerun.first)
    if "cluster" in change:
        first["run_config"]["cluster"] = change["cluster"]
    elif "target_cluster" in change:
        first["run_config"]["targets"][1]["cluster"] = change["target_cluster"]
    else:
        first.update(change)
    g = rerun(RuntimeError("must not run"), first)
    assert g["exit_code"] == 2 and rerun.calls == []
    assert "not possible" in gate.text(g)


def test_confirm_of_a_run_with_a_profile(rerun, monkeypatch):
    """The profile is part of the machine fingerprint (every run of a request has one)."""
    monkeypatch.setattr(machine, "describe", DESCRIBE)
    first = copy.deepcopy(rerun.first)
    first["run_config"].update(profile="gh-standard", resources={"memory": "10g"})
    first["machine"] = runner.describe_machine(runconfig.from_dict({**first["run_config"], "queries": "all", "match": None}))
    assert rerun(rerun.first, first)["exit_code"] == 1 and rerun.calls[0].raw["profile"] == "gh-standard"
    monkeypatch.setattr(machine, "_cpu_model", lambda: "another CPU")
    g = rerun(rerun.first, first)
    assert g["exit_code"] == 2 and "another kind of machine" in g["confirm"]["error"] and len(rerun.calls) == 1


def test_confirm_refuses_another_build(rerun, monkeypatch):
    monkeypatch.setattr(FakeEngine, "moved", "base")
    g = rerun(RuntimeError("must not run"))
    assert g["exit_code"] == 2 and rerun.calls == [] and "another build" in g["confirm"]["error"]
    # a branch that moved is noticed before it is built
    FakeEngine.resolved.clear()
    monkeypatch.setattr(trino_target, "source_of", lambda spec: {"commit": "newer"})
    g = rerun(RuntimeError("must not run"))
    assert g["exit_code"] == 2 and FakeEngine.resolved == [] and "another build" in g["confirm"]["error"]
    # only trinodb/trino@<release> stands for a published image
    first = copy.deepcopy(rerun.first)
    first["run_config"]["targets"][1]["source"] = "github:xtrinodb/trino@484"
    assert rerun(RuntimeError("must not run"), first)["exit_code"] == 2 and FakeEngine.resolved == []


def refused(rerun, edit):
    """The re-run is refused before any target is resolved or looked up."""
    first = copy.deepcopy(rerun.first)
    edit(first["run_config"])
    g = rerun(RuntimeError("must not run"), first)
    assert (g["exit_code"], rerun.calls, FakeEngine.resolved) == (2, [], []), g["confirm"]
    return g["confirm"]["error"]


def test_confirm_never_runs_a_command_from_the_result(rerun, monkeypatch, tmp_path):
    marker = tmp_path / "ran"
    monkeypatch.undo()   # the real engine and git
    monkeypatch.setattr(machine, "describe", lambda *a, **kw: {"fingerprint": "m"})
    first = copy.deepcopy(rerun.first)
    first["run_config"]["targets"][0]["source"] = f"git:--upload-pack=touch {marker};@{tmp_path}"
    g = gate.confirm(first, gate.evaluate(first), gate.CHECKS, tmp_path / "confirm")
    assert g["exit_code"] == 2 and not marker.exists()
    with pytest.raises(Exception, match="ls-remote"):
        trino_target._commit_of(f"--upload-pack=touch {marker};", str(tmp_path))
    assert not marker.exists()


@pytest.mark.parametrize("source", [
    "git:https://example.com/x.git@main", "tarball:/tmp/x.tar.gz", "tarball:https://example.com/x.tar.gz", "external",
    "github:acme/trino@--upload-pack", "github:-acme/trino@x", "image:-v/x", "image:acme/-x", "484\n", f"github:acme/{'x' * 200}@y", ""])
def test_confirm_only_takes_reviewed_target_forms(rerun, source):
    assert "is not a release" in refused(rerun, lambda c: c["targets"][1].update(source=source))


JVM, CONFIG = ["-XX:OnOutOfMemoryError=touch /tmp/x"], {"plugin.dir": "/tmp/x"}


@pytest.mark.parametrize("settings", [{"jvm": JVM}, {"config": CONFIG},
                                      {"catalog": {"iceberg": {"hive.config.resources": "/etc/passwd"}}}])
@pytest.mark.parametrize("where", ["target", "variant"])
def test_confirm_without_containers_refuses_settings_that_reach_the_host(rerun, monkeypatch, settings, where):
    def edit(c):
        if where == "target":
            c["targets"][0].update(settings)
        else:
            c["variants"] = [{"name": "default", **settings}]

    monkeypatch.setenv("LDBENCH_RUNTIME", "process")
    assert next(iter(settings)) in refused(rerun, edit)
    monkeypatch.delenv("LDBENCH_RUNTIME")
    first = copy.deepcopy(rerun.first)
    edit(first["run_config"])
    assert rerun(rerun.first, first)["exit_code"] == 1     # inside a container they only reach the container
    first["run_config"]["cluster"] = {"type": "process"}
    assert rerun(rerun.first, first)["exit_code"] == 2


def test_confirm_without_containers_takes_reviewed_variants(rerun, monkeypatch):
    monkeypatch.setenv("LDBENCH_RUNTIME", "process")
    first = copy.deepcopy(rerun.first)
    first["run_config"]["variants"] = copy.deepcopy(profiles.variants()["large-dynamic-filters"]["variants"])
    first["run_config"]["targets"][0]["session"] = {"task_concurrency": 1}
    assert gate.confirm_config(first, gate.evaluate(first)).variants[1].overrides.config
    first["run_config"]["variants"][1]["config"]["plugin.dir"] = "/tmp/x"
    with pytest.raises(gate.GateError, match="config"):
        gate.confirm_config(first, gate.evaluate(first))


RELEASES = {"duckdb": ("1.5.4", "2.0.1"), "datafusion": ("56.0.0", "57.0.0")}


@pytest.fixture
def local(rerun, monkeypatch):
    """`rerun` of two releases of an engine in a process: local(edit, engine), and what resolve() got."""
    installed = {}      # what is there now, per release

    class Local:
        def __init__(self, name):
            self.name = name

        def resolve(self, spec, recorded):
            go.asked.append((self.name, spec, recorded))
            return ResolvedTarget(self.name, spec, None, spec, None, installed[spec])

    def go(edit=lambda first: None, engine="duckdb", second=None):
        first, go.asked = copy.deepcopy(rerun.first), []
        for t, c, release in zip(first["run_config"]["targets"], first["configurations"], RELEASES[engine]):
            t.update(source=release, engine=engine)
            c.update(image=None, engine=engine, source={
                "kind": "pypi", "commit": release, "wheels": {f"{engine}-{release}.whl": "a" * 64}})
            if engine == "duckdb":
                c["source"]["extensions"] = {"iceberg": {"url": "x", "sha256": "b" * 64}}
            installed[release] = copy.deepcopy(c["source"])
        again = copy.deepcopy(first) if second is None else second
        edit(first)
        return rerun(again, first)

    monkeypatch.setattr(runner, "get_engine", Local)
    go.installed, go.asked, go.calls = installed, [], rerun.calls
    return go


@pytest.mark.parametrize("engine", list(RELEASES))
def test_confirm_repeats_exact_releases_of_the_engines_in_a_process(local, engine):
    g = local(engine=engine)
    assert g["exit_code"] == 1 and [t.engine for t in local.calls[0].targets] == [engine] * 2, g["confirm"]
    extension = {"iceberg": "b" * 64} if engine == "duckdb" else {}
    assert local.asked == [(engine, r, {f"{engine}-{r}.whl": "a" * 64, **extension})
                           for r in RELEASES[engine]]


def test_confirm_with_the_engine_of_the_whole_run(local):
    def edit(first):
        first["run_config"]["engine"] = "duckdb"
        for t in first["run_config"]["targets"]:
            del t["engine"]

    assert local(edit)["exit_code"] == 1 and len(local.asked) == 2


def not_run(local, edit, engine="duckdb"):
    """The re-run is refused before anything is installed."""
    g = local(edit, engine, RuntimeError("must not run"))
    assert (g["exit_code"], local.calls, local.asked) == (2, [], []), g["confirm"]
    return g["confirm"]["error"]


@pytest.mark.parametrize("source", ["latest", "2.0", "2.0.1rc1", "../2.0.1", "2.0.1\n",
                                    "https://example.com/duckdb.whl", "external", "github:acme/duckdb@x", ""])
def test_confirm_installs_only_exact_releases(local, source):
    for engine in RELEASES:
        error = not_run(local, lambda first: first["run_config"]["targets"][1].update(source=source), engine)
        assert f"is not an exact release of {engine}" in error


@pytest.mark.parametrize("settings", [
    {"config": {"allow_unsigned_extensions": True}},
    {"config": {"datafusion.runtime.temp_directory": "/tmp"}}, {"config": {"threads": "1; x"}},
    {"config": "x"}, {"catalog": {"iceberg": {"a": "b"}}}, {"jvm": ["-Xmx1g"]},
    {"session": {"a": "b"}}, {"init": "x"}])
@pytest.mark.parametrize("where", ["target", "variant"])
@pytest.mark.parametrize("engine", list(RELEASES))
def test_confirm_lets_the_engine_check_its_settings(local, settings, where, engine):
    def edit(first):
        if where == "target":
            first["run_config"]["targets"][0].update(settings)
        else:
            first["run_config"]["variants"] = [{"name": "default", **settings}]

    assert where in not_run(local, edit, engine)


def test_confirm_needs_the_hashes_of_what_was_measured(local):
    for engine in RELEASES:
        error = not_run(local, lambda first: [first["configurations"][1]["source"].pop(k, 0)
                                              for k in ("wheels", "extensions")], engine)
        assert f"does not say which files of {engine} {RELEASES[engine][1]} were measured" in error


@pytest.mark.parametrize("source", [
    "abc", {"wheels": "abc"}, {"wheels": {"a": 5}}, {"wheels": ["a"]},
    {"wheels": {"a": "b"}, "extensions": "abc"}, {"extensions": {"a": 5}},
    {"extensions": {"a": {}}}, {"extensions": {"a": {"sha256": 5}}}])
def test_confirm_says_when_the_hashes_cannot_be_read(local, source):
    error = not_run(local, lambda first: first["configurations"][1].update(source=source))
    assert error == "the recorded hashes cannot be read"


def test_the_commands_need_nothing_that_only_unix_has_to_start():
    code = "import sys; sys.modules['fcntl'] = None; import ldbench.cli, ldbench.gate"
    subprocess.run([sys.executable, "-c", code], check=True)


def test_confirm_refuses_a_plugin_and_a_cluster_for_the_engines_in_a_process(local):
    assert "not 'acme'" in not_run(
        local, lambda first: first["run_config"]["targets"][1].update(engine="acme"))
    assert "cannot be used" in not_run(
        local, lambda first: first["run_config"].update(cluster={"workers": 2, "x": 1}))
    assert "only clusters that ldbench starts" in not_run(
        local, lambda first: first["run_config"].update(cluster={"type": "external"}))


def test_confirm_notices_other_files_in_the_re_run(local):
    def edit(first):   # of the second release; the installation compares them too
        first["configurations"][1]["source"]["wheels"] = {"duckdb-2.0.1.whl": "c" * 64}

    g = local(edit)
    assert g["exit_code"] == 2 and local.calls == [] and "another build" in g["confirm"]["error"]
    first = local()
    assert first["exit_code"] == 1
    second = copy.deepcopy(result(query("base/default"), query("change/default", wall=SLOW)))
    g = local(second=second)      # without the files in it
    assert g["exit_code"] == 2 and "measured another build of base, change" in g["confirm"]["error"]


@pytest.mark.parametrize("change", [
    {"resources": {"memory": "1g\n-XX:OnOutOfMemoryError=x"}}, {"resources": {"memory": "1g", "pids": 1}},
    {"resources": {"cpus": "--privileged"}}, {"cluster": {"type": "docker", "deploy": "x"}},
    {"benchmark": "../../../tmp/x"}, {"engine": "acme"}, {"timeout": "1\nx"}, {"repetitions": 10**9}, {"rounds": "2"},
    *({"profile": p} for p in ("../x", "a/b", "a.yaml", "-x", "a\nb", "", "x" * 65, ["a"], {"name": "a"})),
    {"acme_mode": "5ms"}, {"storage_delay": "../x"}, {"storage_delay": ["s3-standard"]}, {"targets": "x"}, {"access_control": "../x"},
    {"variants": [{"name": "default", "catalog": {"iceberg": {"x": "{s3_secret_key}"}}}]},
    {"variants": [{"name": "default", "init": "x"}]}, {"variants": [{"name": "a\n::error::b"}]}])
def test_confirm_refuses_settings_it_does_not_know(rerun, change):
    refused(rerun, lambda c: c.update(change))


def test_confirm_names_the_setting_it_does_not_know(rerun):
    assert "does not know: acme_mode" in refused(rerun, lambda c: c.update(acme_mode="5ms"))


def test_confirm_repeats_a_simulated_storage_delay_but_not_the_counting_pass(rerun):
    rerun.first["run_config"].update(storage_delay="s3-standard", storage_requests=True)
    rerun(result(query("base/default"), query("change/default")))
    [cfg] = rerun.calls
    assert (cfg.storage_delay, cfg.storage_requests) == ("s3-standard", False)


def test_the_error_of_a_re_run_is_masked_before_it_is_cut(rerun, monkeypatch):
    key = "Q7" * 30
    monkeypatch.setattr(stack, "STACK", replace(stack.STACK, secret_key=key))
    error = rerun(RuntimeError("x" * 470 + key))["confirm"]["error"]
    assert "Q7" not in error and error.endswith("***")


def test_confirm_refuses_settings_that_were_masked(rerun):
    settings = {"catalog": {"iceberg": {"iceberg.rest-catalog.oauth2.credential": "id:hunter22"}}}
    recorded = masking.mask_tree({"variants": [{"name": "default", **settings}]})
    assert "secrets that were masked" in refused(rerun, lambda c: c.update(recorded))


@pytest.mark.parametrize("value", [
    "https://s3.example.com:9000", "https://cat.example.com/v1", "s3://acme-lake/other", "s3://acme-raw/x",
    "arn:aws:iam::123456789012:role/bench"])
def test_confirm_refuses_places_that_were_masked(rerun, monkeypatch, value):
    shared = stack.StackInfo(shared=True, s3_endpoint_host="https://s3.example.com:9000", warehouse_bucket="acme-lake",
                             raw_bucket="acme-raw", catalog_uri_host="https://cat.example.com")
    monkeypatch.setattr(stack, "STACK", shared)
    recorded = stack.mask_secrets({"variants": [{"name": "default", "catalog": {"iceberg": {"x": value}}}]})
    assert value not in str(recorded)
    message = refused(rerun, lambda c: c.update(recorded))
    assert "hides the storage or the catalog" in message and "<" in message
    assert all(stack.PLACEHOLDER.search(to) for _, _, to in stack._place_rules())


def test_confirm_refuses_clusters_that_ldbench_deploys_elsewhere(rerun):
    for kind in ("kubernetes", "command", "external"):
        assert f"not '{kind}'" in refused(rerun, lambda c, kind=kind: c.update(cluster={"type": kind}))


def test_confirm_config_is_a_valid_run_config(rerun):
    cfg = gate.confirm_config(rerun.first, gate.evaluate(rerun.first))
    assert isinstance(cfg, runconfig.RunConfig) and cfg.raw["queries"] == ["q01"] and "match" not in cfg.raw
    assert rerun.first["run_config"]["queries"] == "all"   # the first result is not changed


def test_a_metric_that_only_one_of_two_engines_reports_is_listed():
    """DuckDB has no CPU time and bytes read as Trino defines them; the wall time still decides."""
    def run(wall=FAST, engine="acme"):
        r = result(query("base/default"), query("change/default", wall=wall, cpu=[None] * 6, read=None))
        r["configurations"][1]["engine"] = engine
        return r

    g = judge(run())
    assert (g["exit_code"], g["queries_compared"], g["queries_not_compared"]) == (0, 1, 0)
    assert found(g, "note") == [(None, "change/default", "cpu"), (None, "change/default", "bytes")]
    assert "CPU time not compared: acme does not report it" in gate.text(g)
    assert judge(run(SLOW))["exit_code"] == 1
    assert judge(run(), required=["cpu"])["exit_code"] == 2      # the caller set a limit for it
    assert judge(run(engine="trino"))["exit_code"] == 2          # one engine: something is broken


def test_metrics_of_a_third_target_do_not_matter_for_two_others():
    def duck(cid):
        return query(cid, cpu=[None] * 6, read=None)

    r = result(duck("base/default"), duck("other/default"), query("trino/default"),
               configs=("base/default", "other/default", "trino/default"))
    for c, engine in zip(r["configurations"], ("duckdb", "acme", "trino"), strict=True):
        c["engine"] = engine
    assert judge(r)["exit_code"] == 0
    assert judge(r, required=["cpu"])["exit_code"] == 2
    r["configurations"][1]["engine"] = "duckdb"
    assert judge(r)["exit_code"] == 0


def test_an_engine_without_a_successful_run_is_not_said_to_lack_a_metric():
    r = result(query("base/default"), query("change/default", wall=[], status="error"))
    r["configurations"][1]["engine"] = "acme"
    g = judge(r)
    assert g["exit_code"] == 1 and "does not report it" not in gate.text(g)


def test_free_keys_do_not_stop_a_re_run():
    raw = {"targets": [{"name": "a", "source": "484", "x-note": 1}], "x-common": {}, "variants": [{"name": "v", "x-a": 1}]}
    assert "x-common" not in gate._checked_config(raw)
    with pytest.raises(gate.GateError, match="does not know: other"):
        gate._checked_config({**raw, "other": 1})
