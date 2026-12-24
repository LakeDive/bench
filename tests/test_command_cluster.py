"""Clusters deployed by scripts (`cluster.type: command`): real scripts, real processes, real signals."""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest
import yaml
from click.testing import CliRunner

from ldbench import cli, kube, profiles, request
from ldbench import command_cluster as cc
from ldbench.engines import trino
from ldbench.engines.base import ResolvedTarget

# "servers" are sleep processes; each script notes that it ran, with the ids and the expiry it got
SCRIPTS = {
    "deploy": 'echo "deploy $LDBENCH_RUN_ID $LDBENCH_DEPLOYMENT_ID $LDBENCH_EXPIRES_AT" >> calls; sleep 300 & echo $! >> servers',
    "restart": 'echo "restart $LDBENCH_RUN_ID $LDBENCH_LABEL" >> calls',
    "teardown": ('echo "teardown $LDBENCH_RUN_ID $LDBENCH_DEPLOYMENT_ID $LDBENCH_EXPIRES_AT" >> calls; touch servers; '
                 'for p in $(cat servers); do kill $p 2>/dev/null; done; sleep 0.2'),
    "verify_teardown": ('echo "verify $LDBENCH_RUN_ID $LDBENCH_DEPLOYMENT_ID $LDBENCH_EXPIRES_AT" >> calls; touch servers; '
                        'for p in $(cat servers); do if grep -qsE "^State:.[^Z]" /proc/$p/status; then exit 1; fi; done'),
}


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LDBENCH_RUN_ID", raising=False)
    monkeypatch.setattr(cc, "RETRY_PAUSE", 0.05)
    monkeypatch.setattr(cc, "STOP_GRACE", 1.0)
    monkeypatch.setattr(cc, "_run_id", None)
    cc._deployments.clear()
    yield tmp_path
    for pid in _lines(tmp_path / "servers"):
        try:
            os.kill(int(pid), signal.SIGKILL)
        except ProcessLookupError:
            pass
    cc._deployments.clear()


def _lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def _calls(where: Path) -> list[str]:
    return [line.split()[0] for line in _lines(where / "calls")]


def _alive(where: Path) -> list[str]:
    """Servers that still run (a zombie does not)."""
    out = []
    for pid in _lines(where / "servers"):
        stat = Path(f"/proc/{pid}/stat")
        try:
            if stat.read_text().rsplit(")", 1)[1].split()[0] != "Z":
                out.append(pid)
        except (FileNotFoundError, ProcessLookupError):
            pass
    return out


def _cluster(**change) -> dict:
    c = {"type": "command", "url": "http://trino.example.com:8080", **SCRIPTS, **change}
    return {k: v for k, v in c.items() if v is not None}


def _env(label="a/default") -> dict:
    return {"LDBENCH_WORKERS": "2", "LDBENCH_MEMORY": "4g", "LDBENCH_CPUS": "", "LDBENCH_LABEL": label,
            "LDBENCH_CONFIG_DIR": os.getcwd()}


def _wait(condition, timeout=15):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


# ---------------------------------------------------------------- teardown
def test_ids_and_expiry_reach_every_script(place, monkeypatch):
    monkeypatch.setenv("LDBENCH_RUN_ID", "job-17-1")
    monkeypatch.setenv("LDBENCH_DEPLOYMENT_ID", "0" * 16)   # two runs with it would remove each other's servers
    before = time.time()
    d = cc.start(_cluster(restart=None, max_lifetime="2h"), _env(), "a/default")
    assert _alive(place)
    d.release()
    assert not _alive(place) and _calls(place) == ["deploy", "teardown", "verify"]
    assert {line.split(" ", 1)[1] for line in _lines(place / "calls")} == {f"job-17-1 {d.id} {d.expires_at}"}
    assert d.id != "0" * 16 and cc.Deployment(_cluster(), "").id != d.id
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", d.expires_at)
    assert before + 7200 <= d.expires <= time.time() + 7200
    d.close()
    assert len(cc.finish()) == 1 and _calls(place).count("teardown") == 1   # once, whoever asks
    assert d.record()["teardown"] == {"status": "ok", "attempts": [{"exit_code": 0, "verify_exit_code": 0}],
                                      "verified": True}


def test_no_deployment_outlives_the_run(place, monkeypatch):
    """The caller's LDBENCH_EXPIRES_AT is the end of the whole run, for the second deployment as for the first."""
    def end(seconds):
        text = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))
        monkeypatch.setenv("LDBENCH_EXPIRES_AT", text)
        return text

    given = end(3600)
    for label in "ab":
        d = cc.start(_cluster(restart=None, max_lifetime="2h"), _env(), label)
        d.release()
        assert d.expires_at == given and d.expires <= time.time() + 3600
    assert {line.split()[-1] for line in _lines(place / "calls")} == {given}
    assert cc.Deployment(_cluster(max_lifetime="10m"), "").expires <= time.time() + 600   # the earlier one counts
    end(-1)
    with pytest.raises(RuntimeError, match="LDBENCH_EXPIRES_AT"):
        cc.start(_cluster(), _env(), "c")
    assert _calls(place).count("deploy") == 2
    monkeypatch.setenv("LDBENCH_EXPIRES_AT", "tomorrow")
    with pytest.raises(ValueError, match="LDBENCH_EXPIRES_AT"):
        cc.check(_cluster())


def test_generated_id_is_one_per_process(place):
    assert cc.run_id() == cc.run_id() and cc._RUN_ID.fullmatch(cc.run_id())


@pytest.mark.parametrize("bad", ["Upper", "a b", "$(id)", "-x", "x-", "a" * 64, "a\nb"])
def test_bad_run_id_is_refused(place, monkeypatch, bad):
    monkeypatch.setenv("LDBENCH_RUN_ID", bad)
    with pytest.raises(ValueError, match="LDBENCH_RUN_ID"):
        cc.start(_cluster(), _env(), "a")
    assert _calls(place) == []


def test_teardown_is_retried(place):
    flaky = f'if [ ! -e tried ]; then touch tried; echo teardown >> calls; exit 7; fi; {SCRIPTS["teardown"]}'
    d = cc.start(_cluster(teardown=flaky), _env(), "a")
    d.close()
    assert d.status == "ok" and not _alive(place)
    assert [a["exit_code"] for a in d.attempts] == [7, 0]


def test_failed_teardown_is_reported_and_stops_further_deploys(place, caplog):
    d = cc.start(_cluster(teardown="exit 3", verify_teardown=None, teardown_attempts=2), _env(), "a")
    d.close()
    assert d.record()["teardown"] == {"status": "failed", "attempts": [{"exit_code": 3}] * 2, "verified": None}
    assert "CLUSTER TEARDOWN FAILED" in caplog.text and d.run_id in caplog.text
    with pytest.raises(RuntimeError, match="not deploying another cluster"):
        cc.start(_cluster(), _env(), "b")
    assert _calls(place) == ["deploy"]
    assert d.run_id in cc.notes({"deployments": cc.finish()})[0]


def test_a_failed_teardown_gets_another_round_at_the_end(place, monkeypatch):
    pauses = []
    monkeypatch.setattr(cc, "time", mock.Mock(wraps=time, sleep=pauses.append))
    monkeypatch.setattr(cc, "RETRY_PAUSE", 15.0)
    d = cc.start(_cluster(teardown="test -e over", verify_teardown=None, teardown_attempts=3), _env(), "a")
    d.close()
    assert d.status == "failed" and cc.failed() and pauses == [15, 60]
    (place / "over").touch()   # the cloud's outage
    [r] = cc.finish()
    assert r["teardown"]["status"] == "ok" and len(r["teardown"]["attempts"]) == 4 and not cc.failed()
    assert pauses == [15, 60, 120]


def test_there_is_only_one_more_round(place):
    cc.start(_cluster(teardown="exit 3", verify_teardown=None, teardown_attempts=2), _env(), "a").close()
    assert len(cc.finish()[0]["teardown"]["attempts"]) == len(cc.finish()[0]["teardown"]["attempts"]) == 4


def test_verify_finds_what_a_teardown_left(place):
    d = cc.start(_cluster(teardown="true", teardown_attempts=2), _env(), "a")
    d.close()
    assert d.status == "failed" and d.record()["teardown"]["verified"] is False
    assert d.attempts == [{"exit_code": 0, "verify_exit_code": 1}] * 2


def test_hanging_teardown_is_stopped_with_its_children(place):
    d = cc.start(_cluster(teardown="trap '' TERM; sleep 300 & echo $! >> servers; wait; sleep 300",
                          verify_teardown=None, teardown_attempts=1, teardown_timeout="300ms"), _env(), "a")
    d.close()
    assert d.attempts == [{"exit_code": None}] and d.status == "failed"
    _wait(lambda: len(_alive(place)) == 1)   # only the deployed server; the teardown's own child is gone


def test_no_teardown_is_not_called_ok(place):
    d = cc.start(_cluster(teardown=None, verify_teardown=None, restart=None), _env(), "a")
    d.close()
    assert d.record()["teardown"] == {"status": "not_configured", "attempts": [], "verified": None}


def test_failed_deploy_is_torn_down(place):
    with pytest.raises(RuntimeError, match="deploy command failed with exit code 5"):
        cc.start(_cluster(deploy=SCRIPTS["deploy"] + "; exit 5"), _env(), "a")
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)


def test_deploy_ends_with_the_lifetime(place):
    with pytest.raises(RuntimeError, match="max_lifetime"):
        cc.start(_cluster(deploy=SCRIPTS["deploy"] + "; sleep 300", max_lifetime="1s"), _env(), "a")
    assert "teardown" in _calls(place) and not _alive(place)


@pytest.mark.parametrize("change,message", [
    ({"deploy": None}, "needs `deploy`"), ({"teardown": None}, "needs `teardown`"),
    ({"teardown_attempts": 0}, "teardown_attempts"), ({"max_lifetime": "soon"}, "not a duration"),
    ({"teardown_timeout": 0}, "must be positive")])
def test_unusable_sections_are_refused(place, change, message):
    with pytest.raises(ValueError, match=message):
        cc.check(_cluster(**change))


def test_dataset_build_fails_when_its_cluster_stays(place, monkeypatch):
    c = _cluster(teardown="exit 3", verify_teardown=None, restart=None, teardown_attempts=1)
    Path("cluster.yaml").write_text(yaml.safe_dump({"cluster": c}))

    def build(*args, cluster, **kw):
        cc.start(cluster, _env(), "loader").release()
        return {"id": "tpch_sf1", "tables": {}}

    monkeypatch.setattr(cli.dataset, "build", build)
    r = CliRunner().invoke(cli.main, ["dataset", "build", "--cluster", "cluster.yaml"])
    assert r.exit_code != 0 and "teardown failed" in r.output


# ---------------------------------------------------------------- one deployment for several configurations
def test_reuse_with_a_restart(place):
    c = _cluster()
    with cc.guard([c]):
        cc.start(c, _env("a"), "a").release()
        assert _alive(place)
        cc.start(c, _env("b"), "b").release()
        assert _calls(place) == ["deploy", "restart"] and _lines(place / "calls")[1].endswith(" b")
        other = {**_env("c"), "LDBENCH_MEMORY": "8g"}   # not the same servers: gone before the next deploy
        cc.start(c, other, "c").release()
        assert _calls(place)[2:] == ["teardown", "verify", "deploy"]
        records = cc.finish()
        assert not _alive(place)
    assert [(r["configurations"], r["restarts"]) for r in records] == [(["a", "b"], 1), (["c"], 0)]
    assert "a, b" in cc.notes({"deployments": records})[0]
    assert _calls(place).count("teardown") == 2


def test_no_reuse_without_a_guard_or_after_a_failed_restart(place):
    c = _cluster(restart="exit 4")
    cc.start(c, _env(), "a").release()
    assert not _alive(place)
    with cc.guard([c]):
        cc.start(c, _env(), "a").release()
        with pytest.raises(RuntimeError, match="restart command failed with exit code 4"):
            cc.start(c, _env(), "b")
        assert not _alive(place)
        cc.start(c, _env(), "c")
        assert _calls(place)[-1] == "deploy"
    assert not _alive(place)


def test_expired_deployment_is_not_reused(place):
    c = _cluster()
    with cc.guard([c]):
        d = cc.start(c, _env(), "a")
        d.release()
        d.expires = time.time() - 1
        assert cc.start(c, _env(), "b") is not d


@pytest.mark.parametrize("cluster,memory,gone", [
    (_cluster(), "4g", False), (_cluster(), "8g", True), (_cluster(startup_timeout=5), "4g", True),
    ({"type": "docker"}, "4g", True), (None, "4g", True)])
def test_servers_that_the_next_configuration_does_not_use(place, caplog, cluster, memory, gone):
    c = _cluster()
    env = {**_env(), **cc.sizes(c, {"memory": "4g"})}
    with cc.guard([c]), caplog.at_level("INFO"):
        cc.start(c, env, "a").release()
        [(_, began, _)] = cc.spans()
        cc.tear_down_unused(cluster, {"memory": memory})
        assert (not _alive(place)) == gone == ("does not use the servers" in caplog.text)
        [(labels, start, end)] = cc.spans()
        assert labels == ["a"] and start == began < end
        assert (cc.spans()[0][2] == end) == gone   # the end of the teardown, or now
        cc.tear_down_unused(c, {"memory": "4g"})
        cc.start(c, env, "b").release()
        assert _calls(place)[-1] == ("deploy" if gone else "restart")
        assert ("deploying the same servers again" in caplog.text) == gone
    assert not _alive(place)


def test_servers_are_shared_however_an_engine_writes_their_size(place):
    c = _cluster()
    env = {**_env(), "LDBENCH_WORKERS": "none", "LDBENCH_MEMORY": "4096m"}
    with cc.guard([c]):
        for label in "abc":
            cc.tear_down_unused(c, {"memory": "4g"})
            cc.start(c, env, label).release()
        assert _calls(place) == ["deploy", "restart", "restart"]
        cc.tear_down_unused(c, {"memory": "8g"})
        assert not _alive(place)


@pytest.mark.parametrize("measuring", [True, False])
def test_the_advice_about_a_second_deploy_fits_the_pass(place, caplog, measuring):
    c = _cluster()
    with cc.guard([c]):
        for cluster in (c, {"type": "docker"}, c):
            cc.tear_down_unused(cluster, {"memory": "4g"}, measuring)
            if cluster is c:
                cc.start(c, _env(), "a").release()
    assert "deploying the same servers again: another configuration ran in between" in caplog.text
    assert ("next to each other" in caplog.text) == ("rounds: 1" in caplog.text) == measuring


@pytest.mark.parametrize("workers,ok", [(None, True), (0, True), ("2", True), ("two", False), ([1], False)])
def test_workers_is_a_number_or_empty(place, workers, ok):
    c = _cluster(workers=workers)
    if ok:
        cc.check(c)
        assert cc.sizes(c, {})["LDBENCH_WORKERS"] == str(int(workers or 0))
    else:
        with pytest.raises(ValueError, match="cluster.workers must be a whole number"):
            cc.check(c)


def test_nothing_is_deployed_after_a_failed_early_teardown(place):
    c = _cluster(teardown="test -e over || exit 3; " + SCRIPTS["teardown"], teardown_attempts=1)
    with cc.guard([c]):
        cc.start(c, _env(), "a").release()
        for _ in range(2):   # before each of the next configurations; not a new round of attempts every time
            cc.tear_down_unused({"type": "docker"}, {})
        assert len(cc._deployments[0].attempts) == 1 and _alive(place)
        with pytest.raises(RuntimeError, match="not deploying another cluster"):
            cc.start(c, _env(), "b")
        (place / "over").touch()
        [r] = cc.finish()
    assert r["teardown"]["status"] == "ok" and _calls(place).count("deploy") == 1 and not _alive(place)


# ---------------------------------------------------------------- signals
DRIVER = """
import logging, os, sys, threading, time
logging.basicConfig(level=logging.INFO)
from ldbench import command_cluster as cc
sys.path.insert(0, {tests!r})
import test_command_cluster as t
cc.RETRY_PAUSE = 0.05
cc.STOP_GRACE = 1.0
c = t._cluster({change})
def work():
    d = cc.start(c, t._env(), "a")
    open("measuring", "w").close()
    return d
with cc.guard([c]):
    {body}
"""
MEASURE = "d = work(); time.sleep(300)"


def _run(where: Path, body: str = MEASURE, change: str = "", prefix=()) -> subprocess.Popen:
    code = DRIVER.format(tests=str(Path(__file__).parent), change=change, body=body)
    return subprocess.Popen([*prefix, sys.executable, "-c", code], cwd=where, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)


@pytest.mark.parametrize("sig,code", [(signal.SIGTERM, 143), (signal.SIGINT, -signal.SIGINT),
                                      (signal.SIGHUP, 129), (signal.SIGQUIT, 131)])
def test_a_signal_while_measuring(place, sig, code):
    p = _run(place)
    _wait((place / "measuring").exists)
    p.send_signal(sig)
    err = p.communicate(timeout=20)[1]
    assert p.returncode == code, err
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)


def test_a_signal_that_does_not_wake_the_main_thread(place):
    """As when it arrives just before the main thread starts to wait for the deploy script."""
    body = ("threading.Thread(target=lambda: (time.sleep(1), signal.pthread_kill(threading.get_ident(), "
            "signal.SIGTERM))).start(); work()")
    p = _run(place, "import signal; " + body, f"deploy={SCRIPTS['deploy'] + '; sleep 100'!r}")
    p.communicate(timeout=20)
    assert p.returncode == 143 and _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)


def _in_terminal(where: Path, monkeypatch, teardown: str) -> tuple[subprocess.Popen, int]:
    """A run in a terminal of its own, while it measures; closing the returned file closes the terminal."""
    monkeypatch.setenv("LDBENCH_HOME", str(where / "home"))
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)   # it hides output that could not be written
    code = DRIVER.format(tests=str(Path(__file__).parent), body=MEASURE,
                         change=f"teardown={teardown + SCRIPTS['teardown']!r}, teardown_attempts=1")
    ours, theirs = os.openpty()
    p = subprocess.Popen(["setsid", "--ctty", sys.executable, "-c", code], stdin=theirs, stdout=theirs, stderr=theirs)
    os.close(theirs)
    _wait((where / "measuring").exists)
    return p, ours


def test_a_closed_terminal(place, monkeypatch):
    """The scripts cannot write to a terminal that is gone, and must do their work all the same."""
    p, terminal = _in_terminal(place, monkeypatch, "set -e; echo removing servers; ")
    os.close(terminal)   # the kernel sends SIGHUP
    assert p.wait(timeout=20) == 129
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)
    text = next((place / "home").glob("teardown-*.log")).read_text()
    assert "removing servers" in text and "SIGHUP: tearing the cluster down" in text   # the scripts' and ldbench's own


def test_a_terminal_closed_after_ctrl_c(place, monkeypatch):
    """The teardown started while the terminal was there, and must not need it later."""
    p, terminal = _in_terminal(place, monkeypatch, "set -e; touch began; sleep 1; echo removing servers; ")
    os.write(terminal, b"\x03")
    _wait((place / "began").exists)
    os.close(terminal)
    assert p.wait(timeout=20) == -signal.SIGINT
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)
    text = next((place / "home").glob("teardown-*.log")).read_text()
    assert "removing servers" in text and "SIGHUP: already stopping" in text


def test_nohup_is_respected(place):
    p = _run(place, "import signal; print(repr(signal.getsignal(signal.SIGHUP)), file=sys.stderr)", prefix=["nohup"])
    assert "SIG_IGN" in p.communicate(timeout=20)[1]


def test_more_signals_do_not_cut_the_teardown_short(place):
    p = _run(place, change=f"teardown='echo begin >> calls; sleep 1.5; ' + {SCRIPTS['teardown']!r}")
    _wait((place / "measuring").exists)
    os.killpg(p.pid, signal.SIGINT)   # Ctrl-C in a terminal: the whole foreground group
    _wait(lambda: "begin" in _calls(place))
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        os.killpg(p.pid, sig)
        time.sleep(0.1)
    err = p.communicate(timeout=20)[1]
    assert _calls(place) == ["deploy", "begin", "teardown", "verify"] and not _alive(place)
    assert "already stopping" in err


@pytest.mark.parametrize("body", [
    MEASURE,
    # the dataset loader deploys in a thread of the pool while the main thread waits for it
    "from concurrent.futures import ThreadPoolExecutor\n    with ThreadPoolExecutor(1) as p: p.submit(work).result()"])
def test_a_signal_during_the_deploy(place, body):
    p = _run(place, body, change=f"deploy={SCRIPTS['deploy']!r} + '; sleep 300'")
    _wait(lambda: _alive(place))
    p.send_signal(signal.SIGTERM)
    err = p.communicate(timeout=20)[1]
    assert p.returncode == 143, err
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place)
    assert not (place / "measuring").exists()


def test_a_signal_during_the_last_teardown(place):
    p = _run(place, "work()", change=f"teardown='echo begin >> calls; sleep 1; ' + {SCRIPTS['teardown']!r}")
    _wait(lambda: "begin" in _calls(place))
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=20)
    assert p.returncode == 143
    assert _calls(place) == ["deploy", "begin", "teardown", "verify"] and not _alive(place)


def test_a_signal_during_an_early_teardown(place):
    p = _run(place, "work().release(); cc.tear_down_unused(None, {}); open('next', 'w').close()",
             change=f"teardown='echo begin >> calls; sleep 1; ' + {SCRIPTS['teardown']!r}")
    _wait(lambda: "begin" in _calls(place))
    p.send_signal(signal.SIGINT)
    p.communicate(timeout=20)
    assert p.returncode == -signal.SIGINT and not (place / "next").exists()
    assert _calls(place) == ["deploy", "begin", "teardown", "verify"] and not _alive(place)


def test_no_deploy_after_a_signal(place):
    p = _run(place, "work().close()\n    try: open('idle', 'w').close(); time.sleep(300)\n"
             "    except SystemExit: work()")
    _wait((place / "idle").exists)
    p.send_signal(signal.SIGTERM)
    err = p.communicate(timeout=20)[1]
    assert "the run is stopping" in err and _calls(place) == ["deploy", "teardown", "verify"]


@pytest.mark.parametrize("second", [None, {"type": "docker"}, _cluster()])
def test_a_later_run_in_the_same_process_starts_clean(place, second):
    """As the GitLab bot does with several issues: a failed teardown is reported for its own run only."""
    with cc.guard([_cluster()]):
        first = cc.start(_cluster(teardown="exit 3", teardown_attempts=1), _env(), "a")
        first.release()
        assert len(cc.finish()) == 1
    assert cc.failed()
    with cc.guard([second]):
        assert cc.finish() == [] and not cc.failed() and cc.run_id() != first.run_id


def test_other_clusters_keep_their_signal_handling(place):
    before = signal.getsignal(signal.SIGTERM), threading.active_count()
    with cc.guard([{"type": "docker"}, None]):
        assert (signal.getsignal(signal.SIGTERM), threading.active_count()) == before
    with cc.guard([_cluster()]):
        assert signal.getsignal(signal.SIGTERM) != before[0]
    assert (signal.getsignal(signal.SIGTERM), threading.active_count()) == before


# ---------------------------------------------------------------- a killed ldbench
@pytest.fixture
def profile(place, monkeypatch):
    """The scripts belong to a reviewed cluster profile, `own`."""
    monkeypatch.setenv("LDBENCH_HOME", str(place / "home"))
    monkeypatch.setenv("LDBENCH_PROFILES_DIR", str(place / "profiles"))
    monkeypatch.setenv("SECRET_FOR_SCRIPTS", "hunter2")

    def write(**change):
        (place / "profiles" / "clusters").mkdir(parents=True, exist_ok=True)
        (place / "profiles" / "clusters" / "own.yaml").write_text(
            yaml.safe_dump({"name": "own", "cluster": _cluster(**change)}))
    write()
    return write


def _kill(p: subprocess.Popen) -> None:
    p.kill()
    p.wait(timeout=20)
    p.stderr.close()   # not read to its end: the servers have it too


def _cleanup(where: Path, *args) -> tuple[int, str]:
    r = subprocess.run([sys.executable, "-m", "ldbench.cli", "request", "cleanup", *args], cwd=where, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60, check=False)
    return r.returncode, r.stdout


def _notes(where: Path) -> list[Path]:
    return list((where / "home" / "command-runs").glob("*"))


def test_cleanup_after_a_killed_run(place, profile):
    p = _run(place)
    _wait((place / "measuring").exists)
    code, out = _cleanup(place)
    assert code == 0 and "still running" in out and _alive(place)
    _kill(p)
    [note] = _notes(place)
    assert _alive(place) and "hunter2" not in note.read_text() and "sleep" not in note.read_text()
    code, out = _cleanup(place)
    assert code == 0, out
    assert _calls(place) == ["deploy", "teardown", "verify"] and not _alive(place) and not _notes(place)
    assert len({line.split(" ", 1)[1] for line in _lines(place / "calls")}) == 1   # the same id and expiry
    assert _cleanup(place)[0] == 0 and len(_calls(place)) == 3


def _cancelled(where: Path, change: str = "") -> int:
    """A step of a cancelled GitHub job whose shell did not pass the signals on; returns the pid of its ldbench."""
    code = DRIVER.format(tests=str(Path(__file__).parent), change=change, body=MEASURE)
    (where / "driver.py").write_text(code)
    with (where / "log").open("w") as out:
        step = subprocess.Popen(["bash", "-e", "-c", f"{sys.executable} driver.py\ntrue"], cwd=where, stdout=out,
                                stderr=out, start_new_session=True)
    _wait((where / "measuring").exists)
    step.send_signal(signal.SIGINT)
    time.sleep(0.3)
    step.send_signal(signal.SIGTERM)
    time.sleep(0.3)
    step.kill()
    step.wait()
    [note] = _notes(where)
    return json.loads(note.read_text())["pid"]


def test_the_last_step_of_a_cancelled_job(place, profile, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    pid = _cancelled(place)
    assert kube._process_start(pid) and _alive(place)   # nobody told it
    monkeypatch.setenv("GITHUB_RUN_ID", "8")            # another job on the same machine
    assert _cleanup(place, "--stop")[0] == 0 and _alive(place)
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    code, out = _cleanup(place, "--stop")
    assert code == 0, out
    assert not kube._process_start(pid) and not _alive(place) and not _notes(place)
    assert _calls(place) == ["deploy", "teardown", "verify"]   # by the run itself, not by both


def test_a_cancelled_run_that_does_not_end(place, profile, monkeypatch):
    """It is killed after a while, with the teardown script that hangs, before the teardown starts again."""
    teardown = "test -e tried || { touch tried; sleep 100; }; " + SCRIPTS["teardown"]
    profile(teardown=teardown)
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    monkeypatch.setattr(kube, "STOP_WAIT", 2)
    cc.profiles.clusters.cache_clear()
    pid = _cancelled(place, f"teardown={teardown!r}")
    r = CliRunner().invoke(cli.main, ["request", "cleanup", "--stop"])
    cc.profiles.clusters.cache_clear()
    assert r.exit_code == 0, r.output
    assert not kube._process_start(pid) and not _alive(place) and not _notes(place)
    assert _calls(place) == ["deploy", "teardown", "verify"]


def test_cleanup_stops_the_deploy_script_first(place, profile):
    """It has a session of its own: killing ldbench does not end it, and it would go on starting servers."""
    more = "; sleep 1; touch deploying; sleep 1.5; sleep 300 & echo $! >> servers"
    profile(deploy=SCRIPTS["deploy"] + more)
    p = _run(place, change=f"deploy={SCRIPTS['deploy'] + more!r}")
    _wait((place / "deploying").exists)
    _kill(p)
    code, out = _cleanup(place)
    assert code == 0 and "stopping the script" in out
    time.sleep(1.5)
    assert len(_lines(place / "servers")) == 1 and not _alive(place)


def test_cleanup_tries_a_failed_teardown_again(place, profile):
    change = {"teardown": "test -e over || exit 3; " + SCRIPTS["teardown"], "teardown_attempts": 1}
    profile(**change)
    p = _run(place, "work()", ", ".join(f"{k}={v!r}" for k, v in change.items()))
    assert p.wait(timeout=20) == 0
    p.stderr.close()
    code, out = _cleanup(place)
    assert code != 0 and "TEARDOWN FAILED" in out and _notes(place) and _alive(place)
    (place / "over").touch()
    assert _cleanup(place)[0] == 0 and not _notes(place) and not _alive(place)


def _killed(where: Path) -> Path:
    p = _run(where)
    _wait((where / "measuring").exists)
    _kill(p)
    [note] = _notes(where)
    return note


def test_cleanup_keeps_the_note_until_the_servers_are_gone(place, profile):
    note = _killed(place)
    profile(teardown=None)   # the profile was changed since
    for _ in range(2):
        code, out = _cleanup(place)
        assert code != 0 and "no teardown command any more" in out and note.exists() and _alive(place)
    profile()
    assert _cleanup(place)[0] == 0 and not note.exists() and not _alive(place)


def test_cleanup_takes_the_ids_from_the_note_alone(place, profile, monkeypatch):
    note = _killed(place)
    for name, value in (("RUN_ID", "Not valid"), ("DEPLOYMENT_ID", "0" * 16), ("EXPIRES_AT", "never")):
        monkeypatch.setenv(f"LDBENCH_{name}", value)
    good = json.loads(note.read_text())
    for name, bad in (("RUN_ID", "a b"), ("DEPLOYMENT_ID", ""), ("DEPLOYMENT_ID", None), ("EXPIRES_AT", "soon")):
        note.write_text(json.dumps({**good, "env": {**good["env"], f"LDBENCH_{name}": bad}}))
        code, out = _cleanup(place)
        assert code != 0 and f"no valid LDBENCH_{name}" in out and _calls(place) == ["deploy"] and note.exists()
    note.write_text(json.dumps(good))
    assert _cleanup(place)[0] == 0 and not _alive(place)
    assert len({line.split(" ", 1)[1] for line in _lines(place / "calls")}) == 1


def test_cleanup_names_a_run_of_another_machine(place, profile):
    note = _killed(place)
    note.write_text(json.dumps({**json.loads(note.read_text()), "host": "bench-2"}))
    code, out = _cleanup(place)
    assert code == 0 and "belongs to another machine, bench-2" in out
    assert note.exists() and _calls(place) == ["deploy"]


def test_cleanup_does_not_know_the_scripts_of_a_file(place, profile):
    profile(teardown="touch wrong")   # not the scripts of this run
    p = _run(place)
    _wait((place / "measuring").exists)
    _kill(p)
    code, out = _cleanup(place)
    assert code != 0 and "run its teardown yourself, with LDBENCH_RUN_ID=ldb-" in out
    assert _calls(place) == ["deploy"] and not (place / "wrong").exists() and _notes(place)


def test_no_note_stays_after_a_normal_end(place, profile):
    with cc.guard([_cluster()]):
        cc.start(_cluster(), _env(), "a").release()
        assert _notes(place)
    assert not _notes(place)


# ---------------------------------------------------------------- the engine
@pytest.fixture
def engine(place, monkeypatch):
    """The Trino engine without an image: only the deploy side is real."""
    monkeypatch.setenv("LDBENCH_HOME", str(place / "home"))
    monkeypatch.setattr(trino.TrinoEngine, "_render", lambda *a, **k: ({}, {}, [], "-Xmx1G"))
    state = {"info": {"starting": False, "nodes": 3, "workers": 2, "node_versions": ["484"], "version": "484",
                      "environment": "x"}, "urls": [], "uptime": "0.00s"}

    def info(url, *a, **k):
        state["urls"].append(url)
        if isinstance(state["info"], Exception):
            raise state["info"]
        return state["info"]

    class Response:
        def json(self):
            return {"uptime": state["uptime"]}

    monkeypatch.setattr(trino, "_cluster_info", info)
    monkeypatch.setattr(trino.requests, "get", lambda *a, **k: Response())
    state["start"] = lambda cluster, label="a": trino.ENGINE.start(
        ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484, {}), {}, {"memory": "4g"}, label=label,
        cluster={**cluster, "workers": 2})
    return state


def test_engine_deploys_and_tears_down(place, engine):
    r = engine["start"](_cluster())
    assert _alive(place) and engine["urls"][-1] == "http://trino.example.com:8080"
    assert r.effective_config["cluster"]["restarted"] is False
    r.stop()
    assert not _alive(place)


def test_engine_uses_the_address_the_deploy_script_found(place, engine):
    write = "; echo http://10.0.0.7:8080 > $LDBENCH_CONFIG_DIR/coordinator-url"
    r = engine["start"](_cluster(url=None, deploy=SCRIPTS["deploy"] + write))
    assert r.base_url == "http://10.0.0.7:8080" and "10.0.0.7" not in str(r.effective_config["cluster"].get("url"))
    r.stop()
    for bad in ("", "; echo file:///etc/passwd > $LDBENCH_CONFIG_DIR/coordinator-url",
                "; echo http://user:pw@10.0.0.7 > $LDBENCH_CONFIG_DIR/coordinator-url"):
        with pytest.raises(RuntimeError, match="coordinator-url"):
            engine["start"](_cluster(url=None, deploy=SCRIPTS["deploy"] + bad))
        assert not _alive(place)


def test_engine_tears_down_when_trino_never_gets_ready(place, engine):
    engine["info"] = OSError("connection refused")
    c = _cluster(startup_timeout=0.1)
    with cc.guard([c]):
        with pytest.raises(TimeoutError):
            engine["start"](c)
        assert not _alive(place)   # although it could be reused


def test_engine_notices_a_restart_that_did_nothing(place, engine):
    c = _cluster()
    with cc.guard([c]):
        engine["start"](c).stop()
        r = engine["start"](c, "b")
        assert r.effective_config["cluster"]["restarted"] is True
        r.stop()
        for uptime in ("12.00m", None):
            engine["uptime"] = uptime
            engine["start"](c, "fresh").stop() if not _alive(place) else None
            with pytest.raises(RuntimeError, match="did not restart Trino"):
                engine["start"](c, "c")
            assert not _alive(place)


def test_two_engines_share_the_servers(place, engine, monkeypatch):
    class Fork(type(trino.ENGINE)):
        name = "fork"

    note = '; echo "$LDBENCH_ENGINE $LDBENCH_WORKERS $LDBENCH_MEMORY" >> engines'
    c = _cluster(deploy=SCRIPTS["deploy"] + note, restart=SCRIPTS["restart"] + note)
    with cc.guard([c]):
        engine["start"](c).stop()
        cc.tear_down_unused({**c, "workers": 2}, {"memory": "4g"})
        monkeypatch.setattr(trino, "ENGINE", Fork())
        engine["start"](c, "b").stop()
        [d] = cc.finish()
    assert _calls(place) == ["deploy", "restart", "teardown", "verify"] and d["configurations"] == ["a", "b"]
    assert _lines(place / "engines") == ["trino 2 4g", "fork 2 4g"]
    assert "with the engine restarted in between" in cc.notes({"deployments": [d]})[0]


# ---------------------------------------------------------------- where scripts come from
def test_command_profiles_never_start_without_a_maintainer(tmp_path, monkeypatch):
    """Requests name a reviewed profile; its scripts are not theirs to give, and it is never auto-approved."""
    (tmp_path / "clusters").mkdir()
    (tmp_path / "clusters" / "own-servers.yaml").write_text(
        "name: own-servers\ntitle: x\nstatus: available\nrunner: ubuntu-latest\nauto_approve: true\n"
        "cluster: {type: command, url: 'http://trino.example.com:8080', deploy: ./deploy.sh, teardown: ./teardown.sh}\n"
        "resources: {memory: 4g}\nscale_factors: {tpch: [1]}\nmax_targets: 2\n")
    monkeypatch.setenv("LDBENCH_PROFILES_DIR", str(tmp_path))
    if hasattr(profiles.cluster, "cache_clear"):
        profiles.cluster.cache_clear()
    req = request.validate(request.Request(targets=["484"], profile="own-servers", benchmark="tpch", scale_factor="1"))
    assert request.auto_approve_blocker(req)
