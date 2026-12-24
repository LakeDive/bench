"""`time_use` of result.json: the clocks, whole runs with stand-ins for the engines, and who reads it."""

import json
import subprocess
import time

import pytest
import test_engines
import test_load
from click.testing import CliRunner

from ldbench import cli, command_cluster, load, report, runner, site, timeuse
from ldbench.engines import trino
from ldbench.engines.base import ResolvedTarget, StatementResult
from ldbench.report import loadreport
from ldbench.util import StopWaiting

two_engines, run_load = test_engines.two_engines, test_load.run


class Time:
    """time.monotonic() that only moves when told to."""
    now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = Time()
    monkeypatch.setattr(time, "monotonic", fake)
    monkeypatch.setattr(command_cluster, "_deployments", [])
    return fake


def _adds_up(use: dict) -> None:
    for u in [use, *use["configurations"]]:
        assert sum(u["parts"].values()) == pytest.approx(u["seconds"], abs=1e-6)
        assert all(s > 0 for s in u["parts"].values()) and set(u["parts"]) <= set(timeuse.PARTS)
    assert use["parts"].get("configurations", 0) == pytest.approx(
        sum(c["seconds"] for c in use["configurations"]), abs=0.02)
    assert 0 <= use.get("busy_share", 0) <= 1


# ---------------------------------------------------------------- the clocks
def test_every_moment_belongs_to_one_part(clock):
    c = timeuse.Clock("start")
    clock.sleep(3)
    c.switch("other")
    with pytest.raises(OSError), c.part("measured"):
        clock.sleep(2)
        with c.part("plans"):
            clock.sleep(1)
        raise OSError
    clock.sleep(4)
    assert c.record() == {"seconds": 10, "parts": {"start": 3, "plans": 1, "measured": 2, "other": 4}}
    clock.sleep(1)
    c.end()
    clock.sleep(9)
    c.end()
    assert c.record()["parts"]["other"] == 5


@pytest.mark.parametrize("took,parts", [
    (7, {"ramp": 1, "measured": 5, "drain": 1}), (4, {"ramp": 1, "measured": 3}), (0.5, {"ramp": 0.5})])
def test_a_part_that_began_earlier(clock, took, parts):
    c = timeuse.Clock()
    with c.part("ramp"):
        clock.sleep(took)
        c.switch("measured", 1)
        c.switch("drain", 5)
    assert c.record()["parts"] == parts


def test_a_run(clock):
    began = clock.now
    clock.sleep(5)
    times = timeuse.TimeUse(began)
    for rnd in range(2):
        c = times.next("a/x", rnd, None, {})
        clock.sleep(2)
        with c.part("measured"):
            clock.sleep(6)
        times.done()
        clock.sleep(1)
    with times.extra_pass():
        clock.sleep(50)
    use = times.record()
    _adds_up(use)
    assert use["parts"] == {"prepare": 5, "configurations": 16, "extra_passes": 50, "other": 2}
    assert [(c["id"], c["round"], c["parts"]) for c in use["configurations"]] == [
        ("a/x", rnd, {"start": 2, "measured": 6}) for rnd in range(2)]
    assert (use["up_seconds"], use["busy_share"]) == (16, 0.75) and "deployments" not in use
    assert "extra passes 50.0 s" in timeuse.text({"time_use": use})


def test_servers_count_from_the_deploy_to_the_end_of_the_teardown(clock, monkeypatch):
    """Also between two configurations; time in which servers and a configuration were up counts once."""
    spans = []
    monkeypatch.setattr(command_cluster, "spans", lambda: spans)
    times = timeuse.TimeUse()
    c = times.next("a/x", 0, None, {})
    spans[:] = [(["a/x"], clock.now, clock.now + 100)]   # torn down 30 s after the passes
    with c.part("measured"):
        clock.sleep(30)
    times.done()
    clock.sleep(20)
    with times.extra_pass():
        clock.sleep(20)
    with times.teardown():
        clock.sleep(30)
    use = times.record()
    assert use["parts"] == {"configurations": 30, "extra_passes": 20, "teardown": 30, "other": 20}
    assert use["deployments"] == [{"configurations": ["a/x"], "seconds": 100}]
    assert (use["up_seconds"], use["busy_share"]) == (80, 0.375)


def test_a_run_in_which_nothing_was_up(clock):
    clock.sleep(1)
    use = timeuse.TimeUse(clock.now - 1).record()
    assert use == {"seconds": 1, "parts": {"prepare": 1}, "configurations": [], "up_seconds": 0}
    assert timeuse.text({"time_use": use}) is None and timeuse.text({}) is None


# ---------------------------------------------------------------- executions
def test_a_retry_pause_is_no_execution(clock, monkeypatch):
    errors = [RuntimeError("NO_NODES_AVAILABLE")]
    monkeypatch.setattr(runner.time, "sleep", clock.sleep)

    class Session:
        def execute(self, sql):
            clock.sleep(2)
            if errors:
                raise errors.pop()
            clock.sleep(1)   # its statistics
            return StatementResult([], [], None, 2000.0, {})
    c = timeuse.Clock()
    runner._execute_statement(Session(), "SELECT 1", c, "warmup")
    parts = c.record()["parts"]
    assert parts.pop("other") >= 1 and parts == {"warmup": 4, "statistics": 1}


# ---------------------------------------------------------------- whole runs
def test_a_benchmark(two_engines, monkeypatch):
    real = runner._capture_plan
    monkeypatch.setattr(runner, "_capture_plan", lambda *a: time.sleep(0.01) or real(*a))
    res, _, summary, _ = two_engines(rounds=2)
    use = res["time_use"]
    _adds_up(use)
    assert [(c["id"], c["round"]) for c in use["configurations"]] == [
        ("base/default", 0), ("acme/default", 0), ("base/default", 1), ("acme/default", 1)]
    assert "plans" in use["configurations"][0]["parts"] and "plans" not in use["configurations"][2]["parts"]
    assert "Queries ran in " in summary
    assert "time_use" not in report.load_results([_path(res)] * 2)   # one of two runs says nothing about both
    assert site._compact_result(res)["time_use"] == use
    old = {k: v for k, v in res.items() if k != "time_use"}
    assert "time_use" not in site._compact_result(old)
    assert "Queries ran in " not in report.markdown(old, report.analyze(old))


def _path(res):
    [path] = (cli.stack.home().parent / "out").glob(f"{res['run_id']}/result.json")
    return path


def test_a_configuration_that_does_not_start_or_fails(two_engines, acme, monkeypatch):
    def fail(*args, **kw):
        time.sleep(0.02)
        raise RuntimeError
    monkeypatch.setattr(type(acme), "start", fail)
    monkeypatch.setattr(runner, "measure_query", fail)
    res, *_ = two_engines()
    _adds_up(res["time_use"])
    base, other = res["time_use"]["configurations"]
    assert base["parts"]["other"] >= 0.02 and other["parts"]["start"] >= 0.02
    assert res["time_use"]["busy_share"] == 0   # known: no query ran


def test_the_result_before_an_extra_pass_has_one_too(two_engines, monkeypatch):
    seen = []

    def run_profile_pass(cfg, bench, resolved, manifests, folder):
        seen.append(json.loads((folder / "result.json").read_text())["time_use"])
        time.sleep(0.05)
        return {}
    monkeypatch.setattr("ldbench.profiling.run_profile_pass", run_profile_pass)
    res, *_ = two_engines(profile_mode=True)
    _adds_up(seen[0])
    _adds_up(res["time_use"])
    assert "extra_passes" not in seen[0]["parts"] and res["time_use"]["parts"]["extra_passes"] >= 0.05
    assert res["time_use"]["up_seconds"] == pytest.approx(seen[0]["up_seconds"], abs=0.01)


def test_a_load_test_counts_its_phases_once(run_load):
    """Four users at the same time: the parts are no longer than the phases."""
    spec = {**test_load.SPEC, "users": 4, "ramp": "200ms", "duration": "500ms", "warmup": 1}
    res = run_load(test_load._config("acme", load=spec))
    [c] = res["time_use"]["configurations"]
    _adds_up(res["time_use"])
    assert c["parts"]["ramp"] == pytest.approx(0.2, abs=0.01)
    assert c["parts"]["measured"] == pytest.approx(0.5, abs=0.01)
    assert "Queries ran in " in loadreport.markdown([res])
    del res["time_use"]
    assert "Queries ran in " not in loadreport.markdown([res])


def test_the_preparation_before_the_run_counts(run_load, tmp_path):
    path = load.run_load(test_load._config("acme"), tmp_path / "out", time.monotonic() - 60)
    assert json.loads(path.read_text())["time_use"]["parts"]["prepare"] >= 60


# ---------------------------------------------------------------- less time without a query
def test_plans_can_be_left_out_of_one_run(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_execute", lambda d, *a, **k: seen.append(d))
    for args in ([], ["--no-plans"]):
        out = CliRunner().invoke(cli.main, ["compare", "484", *args])
        assert out.exit_code == 0, out.output
    assert "capture_plans" not in seen[0] and seen[1] == {**seen[0], "capture_plans": False}


@pytest.mark.parametrize("cluster,interval", [
    ({"type": "process"}, 0.25),
    ({"type": "command", "deploy": "true", "url": "http://trino.example.com:8080"}, 2)])
def test_only_a_local_trino_is_asked_often(monkeypatch, tmp_path, cluster, interval):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("LDBENCH_RUNTIME", "process")
    monkeypatch.setattr(command_cluster, "_deployments", [])
    monkeypatch.setattr(trino.TrinoEngine, "_render", lambda *a, **k: ({}, {}, [], "-Xmx1G"))
    monkeypatch.setattr(trino.TrinoEngine, "_start_process", lambda *a: [])
    seen = {}

    def wait_until(ready, timeout, interval, what):
        seen.update(timeout=timeout, interval=interval)
        raise TimeoutError
    monkeypatch.setattr(trino, "wait_until", wait_until)
    with pytest.raises(TimeoutError):
        trino.ENGINE.start(ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484, {}), {}, {},
                           label="a", cluster=cluster)
    assert seen == {"timeout": 300, "interval": interval}


def test_a_container_that_exited_ends_the_wait(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.delenv("LDBENCH_RUNTIME", raising=False)
    monkeypatch.setattr(trino.TrinoEngine, "_render", lambda *a, **k: ({}, {}, [], "-Xmx1G"))
    asked = []

    def run(cmd, **kw):
        asked.append(cmd[1])
        out = {"inspect": "false\n", "logs": "bad config"}.get(cmd[1], "")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(trino, "run", run)
    with pytest.raises(StopWaiting, match="(?s)exited:.*bad config"):
        trino.ENGINE.start(ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484, {}), {}, {},
                           label="a", cluster={"type": "docker"})
    assert asked.count("inspect") == 1
