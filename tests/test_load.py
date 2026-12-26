"""Load tests on any engine with concurrent sessions, with the fake engine of tests/plugins/acme-engine."""

import dataclasses
import json
import shutil
import sys
import threading
import time

import pytest
from click.testing import CliRunner

from ldbench import benchmarks, live, load, progress, runconfig, runner, site, sqlgroups, stack, telemetry
from ldbench.cli import main
from ldbench.engines.base import ResolvedTarget, StatementResult
from ldbench.engines.trino import Identity, TrinoEngine, TrinoSession, error_kind
from ldbench.report import loadreport

Q06 = "l_quantity < 24"   # only in TPC-H Q06
SPEC = {"users": [1, 2], "duration": "300ms", "ramp": 0, "warmup": 1}


def _config(*engines: str, **extra) -> dict:
    targets = [{"name": e, "engine": e, "source": "484" if e == "trino" else "latest"} for e in engines]
    return {"benchmark": "tpch", "queries": "q01,q03,q06", "targets": targets, "load": SPEC, **extra}


class _TrinoSession:
    """Answers like a Trino session: with statistics, and a wait for them after the last row."""

    last_info = {"resourceGroupId": ["global"]}   # noqa: RUF012

    def execute(self, sql, fetch=True):
        assert not fetch
        time.sleep(0.002)
        time.sleep(0.02)
        return StatementResult(None, ["x"], "q", 2.0, {"total_cpu_ms": 5.0, "physical_input_bytes": 10.0,
                                                       "queued_ms": 1.0}, 3)

    def cancel(self):
        pass

    close = cancel


class _Trino:
    def __init__(self):
        self.effective_config, self.calls = {"config.properties": {}}, []

    def session(self, *args, **kw):
        self.calls.append((args, kw))
        return _TrinoSession()

    def sampler(self, interval):
        return telemetry.HarnessSampler(interval)

    def cluster_profile(self, annotations):
        return {"version": "484"}

    def stop(self):
        pass


@pytest.fixture
def run(acme, monkeypatch, tmp_path):
    """run(run config) -> result.json; `run.started`: every engine it started."""
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(stack, "ensure_up", lambda: None)
    folder = tmp_path / "home" / "state" / "datasets"
    folder.mkdir(parents=True)
    layout = benchmarks.load("tpch").default_layout
    schema = f"tpch_sf1_{layout}".replace("-", "_")
    (folder / f"{schema}.json").write_text(json.dumps(
        {"id": schema, "schema": schema, "layout": {"name": layout}, "tables": {}, "generator": {},
         "loader": {"version": "484"}}))
    started = []

    def start(make):
        def fn(self, target, overrides, resources, **kw):
            started.append(make(target, overrides))
            return started[-1]
        return fn

    monkeypatch.setattr(TrinoEngine, "resolve", lambda self, spec: ResolvedTarget("trino", spec, "img", "484", 484))
    monkeypatch.setattr(TrinoEngine, "start", start(lambda *_: _Trino()))
    module = sys.modules["acme_engine"]
    monkeypatch.setattr(type(acme), "start", start(lambda *a: module.Running(*a)))

    def go(d: dict) -> dict:
        go.path = load.run_load(d, tmp_path / "out")
        return json.loads(go.path.read_text())

    go.started, go.acme = started, module
    return go


def _restarting(monkeypatch, run, when) -> list[str]:
    """Makes the fake engine restart when `when(number of the statement, sql)`; returns the statements it gets."""
    seen = []

    def answer(self, sql):
        seen.append(sql)
        if when(len(seen), sql):
            self.effective_config.setdefault("restarts", []).append("out of memory")
            raise RuntimeError("the engine is gone")
        return [("a", 1)], ["name", "value"]

    monkeypatch.setattr(run.acme.Running, "answer", answer)
    return seen


# ---------------------------------------------------------------- which engines
def test_an_engine_without_concurrent_sessions_is_refused_by_name(acme, monkeypatch):
    assert runconfig.from_dict(_config("trino", "acme", "duckdb"))
    monkeypatch.setattr(type(acme), "capabilities", frozenset({"query_profile"}))
    message = r"load tests run only with engines that have the capability concurrent_sessions, not with acme \(acme\)"
    with pytest.raises(ValueError, match=message):
        runconfig.from_dict(_config("trino", "acme"))
    without = _config("trino", "acme")
    del without["load"]
    assert runconfig.from_dict(without)   # benchmark runs need nothing new


def test_the_command_line_takes_one_engine(acme, monkeypatch):
    seen = []
    monkeypatch.setattr("ldbench.cli._execute", lambda d, *a: seen.append(d))
    for command in ("load", "compare"):
        assert CliRunner().invoke(main, [command, "latest", "1.2", "--engine", "acme"]).exit_code == 0
        assert CliRunner().invoke(main, [command, "484"]).exit_code == 0
        assert seen[-2]["engine"] == "acme" and "engine" not in seen[-1]
        assert {t.engine for t in runconfig.from_dict(seen[-2]).targets} == {"acme"}
        for engines in (["--engine", "acme", "--engine", "trino"], ["--engine", "acme,trino"]):
            out = CliRunner().invoke(main, [command, "latest", *engines])
            assert out.exit_code == 2 and "write a run config" in " ".join(out.output.split())
        assert "unknown engine 'nope'" in CliRunner().invoke(main, [command, "1", "--engine", "nope"]).output
    assert "No such option" in CliRunner().invoke(main, ["sweep", "--engine", "acme"]).output


# ---------------------------------------------------------------- the same work
def test_a_trino_run_keeps_its_workload_id_and_sequences(run):
    """Written down from the code before load tests ran on other engines."""
    res = run({"benchmark": "tpch", "queries": "q03,q06,q13", "targets": [{"name": "t0-484", "source": "484"}],
               "load": {"users": "1,3", "duration": "8s", "ramp": "1s", "think_time": "0s", "mix": {}, "seed": 1,
                        "warmup": 1}} | {"load": SPEC})
    assert res["load"]["queries"] == ["q03", "q06", "q13"] and "left_out" not in res["load"]
    recorded = {"benchmark": "tpch", "sf": "1", "layouts": ["unpartitioned"], "queries": ["q03", "q06", "q13"], "mix": {},
                "users": [1, 3], "duration": 8.0, "ramp": 1.0, "think": 0.0, "seed": 1}
    assert load.workload_id("load", recorded) == "load-44b2de580c48"
    assert res["workload_id"] == load.workload_id("load", {**recorded, "users": [1, 2], "duration": 0.3, "ramp": 0.0})
    lists, left_out, also = load.job_lists(runconfig.from_dict(
        {"benchmark": "tpch", "queries": "all", "targets": ["484"], "load": SPEC}))
    jobs = lists["484", "default"]
    streams = load.user_streams(jobs, 2, 1, {}, "tpch")
    assert [[j.key for j in s[:6]] for s in streams] == [["q14", "q10", "q12", "q05", "q08", "q11"],
                                                         ["q13", "q07", "q01", "q12", "q21", "q06"]]
    streams = load.user_streams(jobs, 2, 1, {"tag:aggregation": 80, "q03+q06": 20}, "tpch")
    assert [[j.key for j in s[:6]] for s in streams] == [["q06", "q03", "q17", "q04", "q17", "q07"],
                                                         ["q20", "q03", "q03", "q20", "q18", "q06"]]
    assert left_out == [] and also == {}


def _refuse_q06(monkeypatch) -> None:
    real = benchmarks.translate

    def translate(sql, *args):
        if Q06 in sql:
            raise benchmarks.TranslationError("write an override")
        return real(sql, *args)

    monkeypatch.setattr(benchmarks, "translate", translate)


def test_the_same_work_has_the_same_id_on_every_engine(run, monkeypatch):
    ids = {name: run(_config(*name.split("+")))["workload_id"] for name in ("trino", "acme", "trino+acme")}
    assert len(set(ids.values())) == 1
    _refuse_q06(monkeypatch)
    trino, alone, mixed = (run(_config(*e)) for e in (("trino",), ("acme",), ("trino", "acme")))
    assert trino["workload_id"] == ids["trino"] and "left_out" not in trino["load"]
    assert alone["workload_id"] == mixed["workload_id"] != ids["trino"]


def test_a_query_that_one_engine_cannot_run_is_left_out_for_all(run, monkeypatch, caplog):
    _refuse_q06(monkeypatch)
    res = run(_config("trino", "acme"))
    assert res["load"]["left_out"] == [{"query": "q06", "configuration": "acme/default", "reason": "write an override"}]
    assert "left out: q06, which acme/default cannot run: write an override" in caplog.text
    for r in res["load_results"].values():
        assert {e["key"] for e in r["events"]} == {"q01", "q03"}
    md = loadreport.markdown([res])
    assert ("Left out for every configuration, so that all of them do the same work:\n\n"
            "- `q06`: acme/default cannot run it: write an override") in md
    sequences = [[e["key"] for e in r["events"] if e["level"] == "u1"] for r in res["load_results"].values()]
    n = min(map(len, sequences))
    assert n > 1 and sequences[0][:n] == sequences[1][:n]


def test_an_override_that_says_not_supported_leaves_the_query_out(run, acme, monkeypatch, tmp_path):
    monkeypatch.setattr(type(acme), "overrides_dir", tmp_path)
    (tmp_path / "tpch").mkdir()
    (tmp_path / "tpch" / "q06.sql").write_text("-- not supported: Acme rounds money\n")
    _, left_out, also = load.job_lists(runconfig.from_dict(_config("acme")))
    assert [x["reason"] for x in left_out] == ["not supported by acme: Acme rounds money"]
    assert also == {"common_queries": ["q01", "q03"]}


def test_the_reason_of_a_query_left_out_is_short_and_masked(acme, monkeypatch):
    def translate(sql, *_):
        raise benchmarks.TranslationError("no function f\npassword=hunter2\n" + "x" * 1000)

    monkeypatch.setattr(benchmarks, "translate", translate)
    _, why = load._load_jobs(benchmarks.load("tpch"), "1", ["q06"], "acme", None)
    assert len(why["q06"]) == 300 and why["q06"].startswith("no function f") and "hunter2" not in why["q06"]


def test_a_mix_that_selects_nothing_common_starts_nothing(run, monkeypatch):
    _refuse_q06(monkeypatch)
    mix = {"load": {**SPEC, "mix": {"q06": 1, "q01": 1}}}
    with pytest.raises(ValueError, match="'q06' matches none of the selected queries"):
        run(_config("trino", "acme", **mix))
    with pytest.raises(ValueError, match="no query runs on every configuration of this load test: q06 on acme/default"):
        run(_config("trino", "acme", queries="q06"))
    assert not run.started
    assert run(_config("trino", **mix))["load_results"]["trino/default"]["events"]


def test_with_trino_alone_every_configuration_has_its_own_list(monkeypatch):
    cfg = runconfig.from_dict({
        "benchmark": "logistics", "queries": "all", "targets": ["484"], "load": SPEC,
        "variants": [{"name": "open"}, {"name": "opa", "access_control": "opa"}]})
    lists, left_out, also = load.job_lists(cfg)
    assert also == {} and len(lists["484", "open"]) < len(lists["484", "opa"])
    needs = [x for x in left_out if x["configuration"] == "484/open" and "needs access control" in x["reason"]]
    assert needs and {x["query"] for x in needs}.isdisjoint(j.key for j in lists["484", "open"])


def test_a_query_that_changes_something_is_left_out(monkeypatch):
    real = benchmarks.Benchmark.query

    def query(self, qid, sf, engine=None):
        q = real(self, qid, sf, engine)
        if qid == "q03":
            q = dataclasses.replace(q, statements=("CREATE VIEW v AS SELECT 1", *q.statements))
        return q

    monkeypatch.setattr(benchmarks.Benchmark, "query", query)
    lists, left_out, _ = load.job_lists(runconfig.from_dict(_config("trino")))
    assert [j.key for j in lists["trino", "default"]] == ["q01", "q06"]
    assert left_out[0]["query"] == "q03" and "CREATE VIEW" in left_out[0]["reason"]


# ---------------------------------------------------------------- one execution
class _Session:
    def __init__(self, run):
        self.run, self.cancelled = run, threading.Event()

    def execute(self, sql, fetch=True):
        return self.run(self, sql, fetch)

    def cancel(self):
        self.cancelled.set()

    def close(self):
        pass


class _Running:
    def __init__(self, execute, **effective_config):
        self.effective_config, self.execute, self.calls = effective_config, execute, []

    def session(self, *args, **kw):
        self.calls.append((args, kw))
        return _Session(self.execute)


def _driver(execute, limit_s=None, listener=None, **effective_config) -> load.Driver:
    running = _Running(execute, **effective_config)
    conf = runner.Configuration("c", TrinoEngine(), running, "s", {"p": 1}, None, {}, limit_s=limit_s)
    return load.Driver(conf, listener=listener)


def _job(sql="SELECT 1", **kw) -> load.Job:
    return load.Job(key=sql, statements=(sql,), group="g", **kw)


def _raise(kind=None):
    def execute(session, sql, fetch):
        e = RuntimeError("broken")
        if kind:
            e.error_kind = kind
        raise e
    return execute


def test_only_a_job_with_an_identity_passes_what_only_trino_has():
    d = _driver(lambda *a: StatementResult(None, [], "q", 1.0, {}, 0))
    d.execute(_job(user="ann"), "l")
    assert d.conf.running.calls == [(("s", {"p": 1}, "ann"), {})]
    who = Identity(user="bob")
    d.execute(_job(user="bob", identity=who), "l")
    assert d.conf.running.calls[1] == (("s", {"p": 1}, "bob"), {"identity": who, "impersonate": False})


def test_rows_are_only_counted():
    got = []

    def execute(session, sql, fetch):
        got.append(fetch)
        return StatementResult([(1,), (2,)] if sql == "rows" else None, [], None, 1.0, {}, 7 if sql == "count" else None)

    d = _driver(execute)
    assert [d.execute(_job(s), "l").get("rows") for s in ("count", "rows", "unknown")] == [7, 2, None]
    assert got == [False] * 3


def test_a_trino_session_reads_in_batches_when_it_only_counts():
    class Cursor:
        query_id, description, left = "q", [("x",)], 2500

        def execute(self, sql):
            pass

        def fetchall(self):
            return [(1,)] * self.left

        def fetchmany(self, n):
            n = min(n, self.left)
            self.left -= n
            return [(1,)] * n

    s = object.__new__(TrinoSession)
    s.conn = type("C", (), {"cursor": lambda self: Cursor()})()
    s.query_info, s.version = False, "484"
    counted, kept = s.execute("x", fetch=False), s.execute("x")
    assert (counted.rows, counted.row_count, len(kept.rows), kept.row_count) == (None, 2500, 2500, 2500)


def test_the_time_limit_of_the_core_is_a_timeout():
    def execute(session, sql, fetch):
        session.cancelled.wait(20)
        raise RuntimeError("interrupted")

    ev = _driver(execute, limit_s=0.05).execute(_job(), "l")
    assert ev["status"] == "timeout" and "longer than 0.05 s" in ev["error"]


@pytest.mark.parametrize(("kind", "status"), [
    (None, "error"), ("timeout", "timeout"), ("cancelled", "cancelled"), ("rejected", "rejected"),
    ("engine_restarted", "engine_restarted"), ("something else", "error")])
def test_the_engine_says_what_kind_of_error_it_was(kind, status):
    assert _driver(_raise(kind)).execute(_job(), "l")["status"] == status


def test_what_the_driver_cancelled_is_cancelled_whatever_the_engine_says():
    def execute(session, sql, fetch):
        session.cancelled.wait(20)
        _raise("rejected")(session, sql, fetch)

    d = _driver(execute)
    level = d.run_closed([[_job()], [_job()]], "l", duration=0.05, drain_timeout=0.05)
    assert [e["status"] for e in d.events] == ["cancelled"] * 2 and level["users"] == 2
    d.conf.running.execute = _raise("rejected")
    assert d.execute(_job(), "next")["status"] == "rejected"   # the next level starts afresh


def test_a_cancel_that_comes_too_early_is_repeated(monkeypatch):
    monkeypatch.setattr(load, "CANCEL_AGAIN_S", 0.05)
    calls = []

    def execute(session, sql, fetch):
        session.cancel = lambda: calls.append(1) or (len(calls) >= 3 and session.cancelled.set())
        assert session.cancelled.wait(20)
        raise RuntimeError("interrupted")

    d = _driver(execute)
    d.run_closed([[_job()]], "l", duration=0.05, drain_timeout=0.05)
    assert len(calls) == 3 and d.events[0]["status"] == "cancelled"


def test_a_query_that_outlives_its_cancel_is_recorded_and_disturbs_every_level_it_runs_into(monkeypatch):
    monkeypatch.setattr(load, "CANCEL_AGAIN_S", 0.05)
    monkeypatch.setattr(load, "CANCEL_FOR_S", 0.1)
    let_go, told, closed = threading.Event(), [], []

    def execute(session, sql, fetch):
        session.close = lambda: closed.append(sql)
        if sql == "stuck":
            assert let_go.wait(20)
        time.sleep(0.01)
        return StatementResult(None, [], None, 10.0, {}, 1)

    listener = type("L", (), {"started": lambda self: None, "finished": lambda self, ev: told.append(ev["key"])})()
    d = _driver(execute, listener=listener)
    first = d.run_closed([[_job("stuck")], [_job("fine")], [_job("stuck")]], "u1", duration=0.05, drain_timeout=0.05)
    second = d.run_closed([[_job("fine")]], "u2", duration=0.05)
    assert "stuck" not in closed and d.in_flight() == 2   # its thread still uses the session
    let_go.set()
    while d.in_flight() or closed.count("stuck") < 2:
        time.sleep(0.01)
    third = d.run_closed([[_job("fine")]], "u3", duration=0.05)
    why = "2 queries still ran after they were cancelled"
    assert [lv.get("disturbed") for lv in (first, second, third)] == [why, why, None]
    stuck = [e for e in d.events if e["key"] == "stuck"]
    assert [(e["level"], e["status"], e["error"]) for e in stuck] == [
        ("u1", "cancelled", "still ran after it was cancelled")] * 2 and told.count("stuck") == 2
    assert load.summarize_level(d.events, first)["status"]["cancelled"] == 2
    assert {e["status"] for e in d.events if e["key"] == "fine"} == {"ok"}


def test_a_level_of_a_run_says_that_a_cancelled_query_still_ran(run, monkeypatch):
    monkeypatch.setattr(load, "CANCEL_AGAIN_S", 0.05)
    monkeypatch.setattr(load, "CANCEL_FOR_S", 0.1)
    let_go, seen = threading.Event(), []

    def answer(self, sql):
        seen.append(sql)
        if len(seen) == 5:
            let_go.wait(20)
        return [("a", 1)], ["name", "value"]

    monkeypatch.setattr(run.acme.Running, "answer", answer)
    monkeypatch.setattr(run.acme.Running, "stop", lambda self: let_go.set())
    r = run(_config("acme", load={**SPEC, "drain_timeout": "50ms"}))["load_results"]["acme/default"]
    assert [s["disturbed"] for s in r["summary"]] == ["1 query still ran after it was cancelled"] * 2
    assert r["summary"][0]["status"]["cancelled"] == 1


@pytest.mark.parametrize("loop", ["open", "closed"])
def test_a_job_that_still_opens_its_session_at_the_drain_timeout_never_starts(monkeypatch, loop):
    sent = []
    d = _driver(lambda session, sql, fetch: sent.append(sql))
    open_session = d.conf.open_session

    def slow(user):
        assert d._stop.wait(20)
        time.sleep(0.05)   # after the first cancel
        return open_session(user)

    monkeypatch.setattr(d.conf, "open_session", slow)
    if loop == "open":
        d.run_open([_job()], "l", drain_timeout=0.05, start_at=time.time())
    else:
        d.run_closed([[_job()]], "l", duration=0.05, drain_timeout=0.05)
    assert [e["status"] for e in d.events] == ["cancelled"] and not sent


def test_a_replay_repeats_a_cancel_too(monkeypatch):
    monkeypatch.setattr(load, "CANCEL_AGAIN_S", 0.05)
    calls = []

    def execute(session, sql, fetch):
        session.cancel = lambda: calls.append(1) or (len(calls) >= 3 and session.cancelled.set())
        assert session.cancelled.wait(20)
        raise RuntimeError("interrupted")

    d = _driver(execute)
    d.run_open([_job()], "l", drain_timeout=0.05, start_at=time.time())
    assert len(calls) == 3 and d.events[0]["status"] == "cancelled"


def test_a_query_that_another_one_took_down_is_engine_restarted():
    restarts, both = [], threading.Barrier(2)

    def execute(session, sql, fetch):
        if sql != "alone":
            both.wait(10)
        if sql != "victim":
            restarts.append("out of memory")
            both.reset()
        else:
            while not restarts:
                time.sleep(0.01)
        raise RuntimeError("connection lost")

    d = _driver(execute, restarts=restarts)
    threads = [threading.Thread(target=d.execute, args=(_job(s), "l")) for s in ("victim", "culprit")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert {e["key"]: e["status"] for e in d.events}["victim"] == "engine_restarted"
    assert d.execute(_job("alone"), "l")["status"] == "error"   # nothing else ran: it was its own doing


def test_trino_names_its_errors():
    assert [error_kind(n) for n in ("EXCEEDED_TIME_LIMIT", "USER_CANCELED", "QUERY_QUEUE_FULL", "SYNTAX_ERROR", None)] == [
        "timeout", "cancelled", "rejected", None, None]


def test_the_wall_time_in_this_process_is_measured_around_the_call():
    def execute(session, sql, fetch):
        time.sleep(0.05)   # e.g. a wait for the engine's lock or post-row stats collection
        return StatementResult(None, [], None, 1.0, {}, 0)

    ev = _driver(execute, client="in-process").execute(_job(), "l")
    assert ev["wall_ms"] >= 50 and ev["engine_wall_ms"] == 1.0
    ev = _driver(execute, client="network").execute(_job(), "l")   # _execute_there() stops at end_of_rows
    assert ev["wall_ms"] == 1.0 and "engine_wall_ms" not in ev
    ev = _driver(execute).execute(_job(), "l")
    assert ev["wall_ms"] == 1.0 and "engine_wall_ms" not in ev


# ---------------------------------------------------------------- restarts
def test_a_level_with_a_restart_is_disturbed_and_the_next_one_is_warm_again(run, monkeypatch):
    warm = 3
    seen = _restarting(monkeypatch, run, lambda n, sql: n == warm + 2)
    res = run(_config("acme", load={**SPEC, "users": [1, 2, 3], "duration": "200ms"}))
    r = res["load_results"]["acme/default"]
    assert [lv.get("disturbed") for lv in r["levels"]] == [
        "the engine restarted during this level: out of memory", None, None]
    assert r["summary"][0]["disturbed"] == r["levels"][0]["disturbed"] and "disturbed" not in r["summary"][1]
    assert {e["level"] for e in r["events"]} == {"u1", "u2", "u3"}   # no warmup, neither the first nor the second
    assert len(seen) == len(r["events"]) + 2 * warm
    assert r["warmup_errors"] == {}   # the second warmup has sessions of its own
    u1 = len([e for e in r["events"] if e["level"] == "u1"])
    assert sorted(seen[warm + u1:2 * warm + u1]) == sorted(seen[:warm])
    md = loadreport.markdown([res])
    assert "| acme/default (disturbed) |" in md
    assert "- acme/default: not comparable: the engine restarted during this level: out of memory" in md
    assert "the engine ended once during the run" in md
    assert [lv.get("disturbed") is not None for lv in site._load_summary(res)["load"]["levels"]] == [True, False, False]


def test_a_level_is_not_warm_when_the_second_warmup_fails(run, monkeypatch):
    seen = []

    def answer(self, sql):
        seen.append(sql)
        if len(seen) == 5:
            self.effective_config["restarts"] = ["out of memory"]
            raise RuntimeError("the engine is gone")
        if self.effective_config.get("restarts") and sql == seen[1]:
            raise RuntimeError("no such file")
        return [("a", 1)], ["name", "value"]

    monkeypatch.setattr(run.acme.Running, "answer", answer)
    r = run(_config("acme"))["load_results"]["acme/default"]
    assert r["levels"][1]["disturbed"] == ("the warmup before this level failed for queries that worked before the "
                                           "restart: q03")
    assert r["warmup_errors"] == {"q03": "no such file"}


def test_levels_that_may_have_read_other_tables_are_disturbed(run, acme, monkeypatch):
    monkeypatch.setattr(type(acme), "tables_changed", lambda self, schemas: "t changed", raising=False)
    result = run(_config("acme", load={**SPEC, "users": [1, 2], "duration": "200ms"}))
    assert [lv["disturbed"] for lv in result["load_results"]["acme/default"]["summary"]] == ["t changed"] * 2


@pytest.mark.parametrize("statement", [2, 5])
def test_a_restart_that_only_the_failed_query_tells_of_counts_too(run, monkeypatch, statement):
    """The second statement is part of the warmup, the fifth of the first level."""
    seen = []

    def answer(self, sql):
        seen.append(sql)
        if len(seen) == statement:
            raise run.acme.Restarted("gone")
        return [("a", 1)], ["name", "value"]

    monkeypatch.setattr(run.acme.Running, "answer", answer)
    r = run(_config("acme"))["load_results"]["acme/default"]
    if statement == 2:
        assert seen[2] == seen[0] and [lv.get("disturbed") for lv in r["levels"]] == [None, None]
    else:
        assert [lv.get("disturbed") for lv in r["levels"]] == [
            "the engine restarted during this level: it did not say why", None]
        assert len(seen) == len(r["events"]) + 6 and r["warmup_errors"] == {}


def _warm(monkeypatch, run, when, passes=1):
    seen = _restarting(monkeypatch, run, when)
    running = run.acme.Running(ResolvedTarget("acme", "latest", None, "1", None), {})
    conf = runner.Configuration("c", None, running, None, {}, None, {})
    jobs, errors = [_job(s) for s in "abcd"], {}
    return load._warm_up(load.Driver(conf), jobs, passes, errors), "".join(seen), errors


def test_a_restart_during_the_warmup_warms_the_queries_before_it_again(run, monkeypatch):
    disturbed, seen, errors = _warm(monkeypatch, run, lambda n, sql: sql == "c")
    assert (disturbed, seen, list(errors)) == (None, "abcabd", ["c"])
    assert _warm(monkeypatch, run, lambda n, sql: sql == "c", passes=2)[1] == "abcabdabd"
    assert _warm(monkeypatch, run, lambda n, sql: False, passes=2)[:2] == (None, "abcdabcd")


def test_a_second_restart_during_the_warmup_disturbs_the_next_level(run, monkeypatch):
    disturbed, seen, _ = _warm(monkeypatch, run, lambda n, sql: sql in "cd")
    assert seen == "abcabd"
    assert disturbed == "the engine restarted again during the warmup before this level: out of memory"
    _restarting(monkeypatch, run, lambda n, sql: n in (2, 3))
    r = run(_config("acme"))["load_results"]["acme/default"]
    assert [lv.get("disturbed") for lv in r["levels"]] == [disturbed, None]


def test_restarts_of_every_round_are_kept(run, monkeypatch):
    _restarting(monkeypatch, run, lambda n, sql: n in (1, 4))
    res = run(_config("acme", rounds=2, load={**SPEC, "users": [1]}, queries="q01"))
    assert res["configurations"][0]["effective_config"]["restarts"] == ["out of memory"] * 2


def test_a_disturbed_level_is_not_compared():
    def entry(label, qps, **extra):
        summary = {"level": "u1", "qps": qps, "between_ms": 1.0, "tables": [{"table": "t", "bytes": qps}], **extra}
        return {"label": label, "run_id": label, "config_id": label, "engine": "acme",
                "levels": [{"name": "u1", "summary": summary, "resource_groups": []}]}

    fine = loadreport.compare_entries([entry("a", 1.0), entry("b", 2.0)])["others"][0]
    assert fine["highlights"] and fine["levels"][0]["metrics"]["qps"]["change"] == 1.0
    assert "not_comparable" not in fine["levels"][0] and "note" not in fine["levels"][0]
    for pair in ([entry("a", 1.0, disturbed="why"), entry("b", 2.0)], [entry("a", 1.0), entry("b", 2.0, disturbed="why")]):
        other = loadreport.compare_entries(pair)["others"][0]
        assert other["highlights"] == [] and other["levels"][0]["not_comparable"] == "why"
        assert other["levels"][0]["metrics"]["qps"] == {"baseline": 1.0, "value": 2.0, "unit": "1/s"}
        assert other["levels"][0]["tables"][0]["bytes"] == {"baseline": 1.0, "value": 2.0}


# ---------------------------------------------------------------- numbers
def test_between_queries():
    ev = [{"vu": 0, "start": 0.0, "wall_ms": 100}, {"vu": 0, "start": 1.15, "wall_ms": 100},
          {"vu": 0, "start": 2.28, "wall_ms": 100}, {"vu": 1, "start": 0.5, "wall_ms": 900}]
    # 50 and 30 ms after 1 s of think time; the second user ran one query only
    assert load.between_queries(ev, 1.0) == {"between_ms": 40.0, "between_share": round(80 / 280, 4)}
    assert load.between_queries(ev[3:]) == {} and load.between_queries([{"start": 1.0, "wall_ms": 1}]) == {}


def _event(**kw) -> dict:
    return {"level": "u1", "key": "a", "group": "a", "start": 1.0, "end": 1.1, "status": "ok", "wall_ms": 100.0, **kw}


def test_totals_that_no_query_reports_are_absent():
    level = {"name": "u1", "users": 1, "start": 0.0, "end": 2.0, "duration_s": 2.0}
    assert "cpu_ms_total" not in load.summarize_level([_event()], level)
    assert load.summarize_level([_event(cpu_ms=0.0)], level)["cpu_ms_total"] == 0
    (g,) = sqlgroups.aggregate([_event()])
    assert set(g) == {"group", "count", "errors", "wall_ms_total", "wall_ms_p50", "wall_ms_p95"}
    (g,) = sqlgroups.aggregate([_event(cpu_ms=1.0, peak_mem=5), _event()])
    assert (g["cpu_ms"], g["cpu_share"], g["peak_mem"]) == (1.0, 1.0, 5) and "queued_ms" not in g
    stats = live.LiveStats(clock=lambda: 0.0)
    stats.level("u1", 0)
    stats.finished(_event(cpu_ms=2.0))
    snap = stats.snapshot()
    assert snap["cpu_ms"] == 2 and not {"input_bytes", "input_rows", "cache_bytes", "storage_bytes"} & set(snap)


def test_sql_groups_are_sorted_by_cpu_only_when_all_have_it():
    a, b = _event(group="a", wall_ms=500.0), _event(group="b", cpu_ms=9.0)
    failed = _event(group="c", status="error", wall_ms=900.0)
    order = lambda *ev: [g["group"] for g in sqlgroups.aggregate(list(ev))]
    assert order(b, a) == ["a", "b"]
    assert order({**a, "cpu_ms": 1.0}, b) == ["b", "a"]
    assert order(failed, {**a, "cpu_ms": 1.0}, b) == ["b", "a", "c"]   # a failed query has no CPU time to report


def test_the_live_view_knows_a_restart_and_leaves_out_what_is_unknown():
    stats = live.LiveStats(sampler=type("S", (), {"samples": [{"ts": 0.0, "client_cpu_cores": 1.0}]}), clock=lambda: 0.0)
    stats.level("u1", 0, users=1)
    stats.finished(_event(status="engine_restarted"))
    snap = progress.sanitize_live(stats.snapshot())
    assert snap["status"] == {"engine_restarted": 1} and "cluster" not in snap
    text = "\n".join(progress.live_markdown(snap))
    assert "engine_restarted 1" in text and "| data |" not in text and "| cluster |" not in text


def test_the_first_sample_of_the_harness_has_no_cpu():
    """There is no time before it to measure, only microseconds."""
    sampler = telemetry.HarnessSampler("1s")
    sampler.start()
    while len(sampler.samples) < 2:
        time.sleep(0.05)
    sampler.stop()
    assert "client_cpu_cores" not in sampler.samples[0] and sampler.samples[1]["client_cpu_cores"] >= 0


# ---------------------------------------------------------------- end to end
def test_a_plugin_runs_a_load_test_next_to_trino(run, tmp_path):
    res = run(_config("trino", "acme", load={**SPEC, "duration": "700ms"}, telemetry={"interval": "1s"}))
    trino, acme = (res["load_results"][c] for c in ("trino/default", "acme/default"))
    conf = {c["id"]: c for c in res["configurations"]}
    assert conf["acme/default"]["not_supported"] == ["cluster_profile", "telemetry"]
    assert "not_supported" not in conf["trino/default"]
    assert run.started[0].calls[0] == ((run.started[0].calls[0][0][0], {"query_max_execution_time": "10m"}, None), {})
    # the harness is sampled for an engine without telemetry
    assert acme["telemetry_info"]["only"] == "harness"
    assert {"client_cpu_cores", "client_in_flight"} <= set(acme["telemetry"][-1]) and "running" not in acme["telemetry"][-1]
    for r in (trino, acme):
        assert [s["level"] for s in r["summary"]] == ["u1", "u2"] and r["summary"][1]["ok"] > 2
        assert {e["vu"] for e in r["events"] if e["level"] == "u2"} == {0, 1}
    assert trino["summary"][0]["between_ms"] >= 15 > acme["summary"][0]["between_ms"]
    assert trino["summary"][0]["cpu_ms_total"] > 0 and "cpu_ms_total" not in acme["summary"][0]
    assert not {"cpu_ms", "input_bytes", "queued_ms", "cpu_share"} & set(acme["groups"][0])
    assert all("engine_wall_ms" in e and "cpu_ms" not in e for e in acme["events"])

    md, page = loadreport.markdown([res]), loadreport.html_report([res])
    assert "- **trino/default**: Trino 484\n" in md
    assert "- **acme/default**: acme 1.2.3; runs on the harness's machine (no network)" in md
    assert "| QPS | between queries | p50 |" in md and "### SQL groups with the most wall time" in md
    assert "different engines: queries per second include what a user waits between two queries (trino/default " in md
    assert "Trino 1.2.3" not in md and "acme 1.2.3" in page

    data = loadreport.analysis([res])
    ours, theirs = data["entries"]
    assert (ours["engine"], theirs["engine"], theirs["client"]) == ("trino", "acme", "in-process")
    timeline = theirs["levels"][1]["timeline"]["latency"]
    assert timeline and not {"input_bps", "cache_bps", "storage_bps", "cpu_cores"} & {k for p in timeline for k in p}
    queries = theirs["levels"][1]["queries"]
    assert queries["most_cpu"] == queries["most_input"] == queries["longest_queued"] == []
    assert not {"cpu_ms", "input_bytes"} & set(queries["by_sql_group"][0])
    by_group = theirs["levels"][1]["experience"]["by"]["sql_group"][0]
    assert not {"cpu_ms_total", "input_bytes_total", "cpu_share", "queued_share"} & set(by_group)
    compared = data["compare"]["others"][0]["levels"][0]
    assert "different engines" in compared["note"] and "change" not in compared["metrics"]["cpu_ms_total"]

    runs = site._load_summary(res)
    assert [c["engine"] for c in runs["configs"]] == ["trino", "acme"] and runs["verified"]
    assert {"between_ms", "between_share"} <= set(runs["load"]["levels"][0])
    out = tmp_path / "site"
    shutil.copytree(run.path.parent, tmp_path / "results" / "runs" / res["run_id"])
    site.build_data(tmp_path / "results", out)
    published = json.loads((out / "runs" / res["run_id"] / "load.json").read_text())
    assert [e["engine"] for e in published["entries"]] == ["trino", "acme"]


def test_every_session_of_an_engine_without_a_timeout_setting_has_the_time_limit(run, monkeypatch):
    monkeypatch.setattr(benchmarks, "translate", lambda sql, *_: "SELECT 'sleep'" if Q06 in sql else sql)
    res = run(_config("acme", timeout="100ms", queries="q06", load={**SPEC, "users": [2]}))
    events = res["load_results"]["acme/default"]["events"]
    assert {e["status"] for e in events} == {"timeout"} and {e["vu"] for e in events} == {0, 1}
    assert res["load_results"]["acme/default"]["warmup_errors"] == {"q06": "cancelled: the query ran longer than 0.1 s"}


# ---------------------------------------------------------------- refusals, stop-early, distinct users, partial totals
def test_refused_and_failed_statements_show_beside_latency_and_mark_not_comparable(run, monkeypatch):
    count = 0

    def answer(self, sql):
        nonlocal count
        count += 1
        # Warmup (3 queries) succeeds; under load, refuse 4 of every 5 statements (80% refused).
        if count > 3 and count % 5 != 0:
            err = RuntimeError("concurrency limit reached")
            err.error_kind = "rejected"
            raise err
        return [("a", 1)], ["name", "value"]

    monkeypatch.setattr(run.acme.Running, "answer", answer)
    res = run(_config("trino", "acme", load={**SPEC, "users": [1], "duration": "250ms"}))
    acme_s = res["load_results"]["acme/default"]["summary"][0]
    assert acme_s["refused"] > 0 and acme_s["refused_share"] > 0.5
    md = loadreport.markdown([res])
    assert "| refused / failed |" in md
    assert "refused (" in md
    assert "| acme/default (not comparable) |" in md
    assert "not comparable:" in md and "exceeds 5% limit" in md

    data = loadreport.analysis([res])
    compared_lv = data["compare"]["others"][0]["levels"][0]
    assert "not_comparable" in compared_lv and "refused" in compared_lv["not_comparable"]
    assert data["compare"]["others"][0]["highlights"] == []

    # Raising max_failure_share above the observed refusal rate makes it comparable again.
    res_high = {**res, "load": {**res["load"], "max_failure_share": 0.95}}
    assert "not_comparable" not in loadreport.analysis([res_high])["compare"]["others"][0]["levels"][0]


def test_stop_early_is_off_by_default_and_skips_higher_levels_when_enabled(run, monkeypatch):
    def always_refuse(self, sql):
        err = RuntimeError("queue full")
        err.error_kind = "rejected"
        raise err

    monkeypatch.setattr(run.acme.Running, "answer", always_refuse)

    # Off by default: runs every user level even with 100% refusals.
    res_default = run(_config("acme", load={**SPEC, "users": [1, 2, 4], "duration": "120ms", "warmup": 0}))
    assert [lv["name"] for lv in res_default["load_results"]["acme/default"]["levels"]] == ["u1", "u2", "u4"]
    assert all("stopped_early" not in lv for lv in res_default["load_results"]["acme/default"]["levels"])

    # Enabled: stops level u1 early and skips u2 and u4.
    res_early = run(_config("acme", load={**SPEC, "users": [1, 2, 4], "duration": "10s", "warmup": 0,
                                          "stop_early": True, "stop_early_share": 0.9,
                                          "stop_early_min_executions": 5}))
    lr = res_early["load_results"]["acme/default"]
    assert [lv["name"] for lv in lr["levels"]] == ["u1"]
    assert "stopped early:" in lr["levels"][0]["stopped_early"]
    assert lr["levels"][0]["skipped_users"] == [2, 4]
    assert lr["summary"][0]["stopped_early"] == lr["levels"][0]["stopped_early"]
    assert lr["summary"][0]["skipped_users"] == [2, 4]
    md = loadreport.markdown([res_early])
    assert "stopped early" in md and "skipped higher user levels: 2, 4" in md
    site_lv = site._load_summary(res_early)["load"]["levels"][0]
    assert site_lv["stopped_early"] == lr["levels"][0]["stopped_early"]
    assert site_lv["skipped_users"] == [2, 4]


def test_distinct_users_per_virtual_user_and_fixed_count(run):
    # Default "one": Trino receives user=None and workload_id stays identical.
    res_one = run(_config("trino", "acme", load={**SPEC, "users": [3], "duration": "200ms"}))
    assert res_one["load"]["distinct_users"] == "one"
    trino_users_one = {args[2] for args, _kw in run.started[0].calls}
    assert trino_users_one == {None}

    # "per-user": each virtual user opens a session as ldbench_u1, ldbench_u2, ldbench_u3.
    res_per = run(_config("trino", "acme", load={**SPEC, "users": [3], "duration": "200ms",
                                                 "distinct_users": "per-user"}))
    assert res_per["load"]["distinct_users"] == "per-user"
    assert res_per["workload_id"] != res_one["workload_id"]
    # started[2] is Trino for res_per (0=trino, 1=acme for res_one)
    trino_users_per = {args[2] for args, _kw in run.started[2].calls if args[2] is not None}
    assert trino_users_per == {"ldbench_u1", "ldbench_u2", "ldbench_u3"}
    for cid in ("trino/default", "acme/default"):
        ev_users = {e.get("user") for e in res_per["load_results"][cid]["events"]}
        assert ev_users == {"ldbench_u1", "ldbench_u2", "ldbench_u3"}
    md = loadreport.markdown([res_per])
    assert "one user name per virtual user" in md

    # Fixed count N=2 with 3 virtual users: round-robin ldbench_u1, ldbench_u2.
    res_n = run(_config("trino", load={**SPEC, "users": [3], "duration": "200ms", "distinct_users": 2}))
    assert res_n["load"]["distinct_users"] == 2
    ev_users_n = {e.get("user") for e in res_n["load_results"]["trino/default"]["events"]}
    assert ev_users_n == {"ldbench_u1", "ldbench_u2"}
    assert "2 distinct user names" in loadreport.markdown([res_n])

    # Invalid distinct_users values fail cleanly.
    for bad in (0, -1, "bogus", True):
        with pytest.raises(ValueError, match="distinct_users"):
            load.LoadSpec.from_dict({**SPEC, "distinct_users": bad})


def test_partial_totals_report_how_many_executions_they_cover():
    level = {"name": "u1", "users": 1, "start": 0.0, "end": 2.0, "duration_s": 2.0}
    evs = [
        _event(cpu_ms=100.0, input_bytes=1000),
        _event(cpu_ms=200.0, input_bytes=2000),
        _event(),   # missing cpu_ms and input_bytes
    ]
    s = load.summarize_level(evs, level)
    assert s["cpu_ms_total"] == 300.0
    assert s["input_bytes_total"] == 3000
    assert s["partial_totals"]["cpu_ms_total"] == {"covered": 2, "total": 3}
    assert s["partial_totals"]["input_bytes_total"] == {"covered": 2, "total": 3}
    notes = loadreport.verdict(s)
    assert any("partial totals:" in n and "CPU covers 2/3 executions" in n and "data read covers 2/3 executions" in n
               for n in notes)
    (g,) = sqlgroups.aggregate(evs)
    assert g["partial_totals"]["cpu_ms"] == {"covered": 2, "total": 3}
    assert g["partial_totals"]["input_bytes"] == {"covered": 2, "total": 3}

    # When every execution reports the stat, partial_totals is omitted.
    full = load.summarize_level([_event(cpu_ms=10.0), _event(cpu_ms=20.0)], level)
    assert "partial_totals" not in full


def test_load_cli_new_options_pass_through(monkeypatch):
    seen = []
    monkeypatch.setattr("ldbench.cli._execute", lambda d, *a: seen.append(d))
    res = CliRunner().invoke(main, [
        "load", "484", "--distinct-users", "per-user", "--max-failure-share", "0.1",
        "--stop-early", "--stop-early-share", "0.85",
    ])
    assert res.exit_code == 0, res.output
    ld = seen[-1]["load"]
    assert ld["distinct_users"] == "per-user"
    assert ld["max_failure_share"] == 0.1
    assert ld["stop_early"] is True
    assert ld["stop_early_share"] == 0.85


def test_load_records_dataset_snapshots_and_flags_different_table_states(run, tmp_path):
    layout = benchmarks.load("tpch").default_layout
    schema = f"tpch_sf1_{layout}".replace("-", "_")
    manifest_file = tmp_path / "home" / "state" / "datasets" / f"{schema}.json"
    manifest_file.write_text(json.dumps({
        "id": schema, "schema": schema, "layout": {"name": layout},
        "tables": {
            "lineitem": {"rows": 6001215, "data_files": 4, "data_bytes": 1000, "snapshot_id": 111111},
            "orders": {"rows": 1500000, "data_files": 2, "data_bytes": 500, "snapshot_id": 222222},
        },
        "generator": {}, "loader": {"version": "484"},
    }))

    res1 = run(_config("trino", load={**SPEC, "users": [1], "duration": "200ms", "warmup": 0}))
    assert res1["datasets"][layout]["tables"]["lineitem"]["snapshot_id"] == 111111
    assert res1["datasets"][layout]["tables"]["orders"]["snapshot_id"] == 222222
    assert res1["dataset"]["tables"]["lineitem"]["snapshot_id"] == 111111
    an1 = loadreport.analysis([res1])
    assert an1["datasets"][layout]["tables"]["lineitem"]["snapshot_id"] == 111111

    # Same table state -> no table-state warning.
    res_same = {**res1, "run_id": "20261226T000001Z-aaaaaa"}
    assert loadreport.dataset_state_diff([res1, res_same]) is None
    assert "different table states" not in loadreport.markdown([res1, res_same])

    # Different snapshot id on lineitem -> clear warning in markdown and load.json.
    res2 = json.loads(json.dumps(res1))
    res2["run_id"] = "20261226T000002Z-bbbbbb"
    res2["datasets"][layout]["tables"]["lineitem"]["snapshot_id"] = 999999
    res2["dataset"]["tables"]["lineitem"]["snapshot_id"] = 999999
    diff = loadreport.dataset_state_diff([res1, res2])
    assert diff and "lineitem" in diff and "111111" in diff and "999999" in diff
    md = loadreport.markdown([res1, res2])
    assert "table state" in md and "111111" in md and "999999" in md
    assert loadreport.analysis([res1, res2])["dataset_diff"] == diff

    # Old result without datasets still opens cleanly; comparing with a new result notes it is not reported.
    old = {k: v for k, v in res1.items() if k not in ("dataset", "datasets")}
    old["run_id"] = "20261220T000000Z-cccccc"
    assert "datasets" not in loadreport.analysis([old])
    assert loadreport.dataset_state_diff([old, {**old, "run_id": "20261220T000001Z-dddddd"}]) is None
    mixed = loadreport.dataset_state_diff([res1, old])
    assert mixed and "not reported" in mixed and old["run_id"] in mixed


def test_stop_early_just_after_measure_start_counts_ramp_refusals():
    # 19 statements refused during ramp (t < measure_start) + 1 ok at measure_start + 0.01s triggers stop_early.
    # The summary must include the ramp events so counts, refusal share and not_comparable agree with stopped_early.
    level = {
        "name": "u4", "users": 4, "start": 100.0, "measure_start": 110.0, "end": 110.2,
        "duration_s": 60.0,
        "stopped_early": "stopped early: 19 of 20 statements refused (95.0%, limit 90%)",
    }
    evs = [
        {"level": "u4", "key": "q01", "group": "q01", "status": "rejected", "wall_ms": 5.0,
         "start": 100.0 + i * 0.5, "end": 100.0 + i * 0.5 + 0.005}
        for i in range(19)
    ] + [
        {"level": "u4", "key": "q01", "group": "q01", "status": "ok", "wall_ms": 20.0,
         "start": 110.01, "end": 110.03},
    ]
    s = load.summarize_level(evs, level)
    assert s["executions"] == 20
    assert s["ok"] == 1
    assert s["refused"] == 19
    assert s["refused_share"] == 0.95
    assert s["success_rate"] == 0.05
    assert s["span_s"] == 10.2
    assert loadreport.failure_incomparable(s) is not None
    notes = loadreport.verdict(s)
    assert any("not comparable" in n and "19 of 20 refused" in n for n in notes)


def test_replay_does_not_apply_synthetic_failure_incomparable_and_spec_rejects_bools():
    # Replay runs expect original failures and do not mark levels not comparable via failure_incomparable.
    high_fail = {"executions": 20, "ok": 10, "status": {"ok": 10, "error": 10}}
    assert loadreport.failure_incomparable(high_fail, threshold=None) is None
    assert loadreport.not_comparable(high_fail, high_fail, max_failure_share=None) is None

    # bool values are rejected in LoadSpec and ignored in _max_failure_share; None falls back to defaults.
    for key in ("max_failure_share", "stop_early_share", "stop_early_min_executions"):
        with pytest.raises(ValueError, match=key):
            load.LoadSpec.from_dict({**SPEC, key: True})
    spec_none = load.LoadSpec.from_dict({**SPEC, "max_failure_share": None, "stop_early_share": None,
                                         "stop_early_min_executions": None})
    assert spec_none.max_failure_share == load.DEFAULT_MAX_FAILURE_SHARE
    assert spec_none.stop_early_share == load.DEFAULT_STOP_EARLY_SHARE
    assert spec_none.stop_early_min_executions == load.DEFAULT_STOP_EARLY_MIN_EXECUTIONS
    assert loadreport._max_failure_share([{"load": {"max_failure_share": True}}, {"load": {"max_failure_share": None}}]) == loadreport.DEFAULT_MAX_FAILURE_SHARE
