"""Runs in a Kubernetes namespace that end badly: cancelled, killed, or with a command that fails. `kubectl` and `helm`
are small programs that keep one ConfigMap (the lock) and note what they are asked to do."""

import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from ldbench import kube
from ldbench.cli import main
from ldbench.util import StopWaiting

ROOT = Path(__file__).parent.parent
TOOL = """#!{python}
import json, os, sys, time
from pathlib import Path
state = Path({state!r})
name, args = Path(sys.argv[0]).name, [a for a in sys.argv[1:] if a not in ("--namespace", "bench")]
with open(state / "calls", "a") as f:
    f.write(f"{{name}} {{' '.join(args)}}\\n")
lock = state / "lock"
def fail(text):
    sys.stderr.write(text)
    raise SystemExit(1)
def write(data):
    n = json.loads(lock.read_text())["metadata"]["resourceVersion"] if lock.exists() else "0"
    lock.write_text(json.dumps({{"metadata": {{"resourceVersion": str(int(n) + 1)}}, "data": data}}))
if name == "helm":
    if args[0] == "install":
        (state / "pid").write_text(str(os.getpid()))
        time.sleep(float(os.environ.get("INSTALL_SECONDS", "0")))
    if args[0] == "uninstall" and os.environ.get("UNINSTALL_FAILS"):
        fail("Error: the server is gone")
    if args[0] == "uninstall" and (state / "pid").exists():
        time.sleep(float(os.environ.get("UNINSTALL_SECONDS", "0")))
elif args[0] == "create":
    if lock.exists():
        fail("Error from server (AlreadyExists)")
    write(dict(a.split("=", 1)[1].split("=", 1) for a in args if a.startswith("--from-literal=")))
elif args[:2] == ["get", "configmap"]:
    print(lock.read_text() if lock.exists() else fail("Error from server (NotFound)"))
elif args[0] == "replace":
    new = json.load(sys.stdin)
    if new["metadata"]["resourceVersion"] != json.loads(lock.read_text())["metadata"]["resourceVersion"]:
        fail("Error from server (Conflict)")
    write(new["data"])
elif args[:2] == ["get", "pods"] and "name" in args:
    print("pod/coordinator")
elif args[0] == "get":
    print('{{"items": []}}')
elif args[0] == "logs":
    sys.stdout.buffer.write(b"caf\\xe9 log\\n")
"""
KUBECONFIG = "apiVersion: v1\nkind: Config\nusers: [{name: u, user: {token: s3cret-token}}]\n"


class Tools:
    def __init__(self, state: Path):
        self.state = state

    @property
    def calls(self) -> str:
        f = self.state / "calls"
        return f.read_text() if f.exists() else ""

    @property
    def owner(self) -> str:
        return json.loads((self.state / "lock").read_text())["data"]["owner"]

    @property
    def notes(self) -> list[Path]:
        return sorted((self.state / "home" / kube.RECORDS).glob("*.json"))

    def wait(self, text: str) -> None:
        for _ in range(200):
            if text in self.calls:
                return
            time.sleep(0.05)
        raise AssertionError(f"no {text!r} in {self.calls}")


@pytest.fixture
def tools(monkeypatch, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "tmp").mkdir()
    for name in ("kubectl", "helm"):
        f = tmp_path / "bin" / name
        f.write_text(TOOL.format(python=sys.executable, state=str(tmp_path)))
        f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))
    monkeypatch.setattr(kube.tempfile, "tempdir", str(tmp_path / "tmp"))
    monkeypatch.setenv("LDBENCH_KUBECONFIG", KUBECONFIG)
    monkeypatch.setattr(kube, "_sessions", {})
    for name in ("CI_JOB_ID", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB"):
        monkeypatch.delenv(name, raising=False)
    return Tools(tmp_path)


RUN = "from ldbench import cli, kube\nk = kube.get({'namespace': 'bench', 'access': 'service'})\nk.acquire()\n"


def _start(tools, code: str, **env) -> subprocess.Popen:
    """A run in a process of its own, once it holds the namespace and does something in it."""
    return subprocess.Popen([sys.executable, "-c", RUN + code],
                            env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _gone(pid: int) -> bool:
    return not kube._process_start(pid)


# a dataset build in a thread of cli._execute's pool, waiting for Helm
BUILD = """
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor() as pool, cli._cancellable(pool):
    pool.submit(k.deploy_trino, {}).result()
"""


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_a_cancelled_dataset_build_ends_and_cleans_up(tools, sig):
    run = _start(tools, BUILD, INSTALL_SECONDS="60")
    tools.wait("helm install")
    time.sleep(0.3)
    run.send_signal(sig)
    started = time.monotonic()
    out, _ = run.communicate(timeout=30)
    assert time.monotonic() - started < 10, out   # it does not wait for Helm
    assert run.returncode != 0
    assert "helm uninstall" in tools.calls.split("helm install")[1]
    assert _gone(int((tools.state / "pid").read_text()))
    assert tools.owner == "" and not list((tools.state / "tmp").iterdir())   # lock, kubeconfig and Helm values


def test_cleanup_after_a_killed_run(tools):
    run = _start(tools, "k.deploy_trino({})", INSTALL_SECONDS="60")
    tools.wait("helm install")
    killed = tools.owner
    before = tools.calls.count("uninstall")
    res = CliRunner().invoke(main, ["request", "cleanup"])   # it is alive: its Trino and its lock stay
    assert res.exit_code == 0 and tools.calls.count("uninstall") == before and tools.owner == killed
    run.kill()
    run.communicate()
    os.kill(int((tools.state / "pid").read_text()), signal.SIGKILL)
    [left] = (tools.state / "tmp").iterdir()
    assert "s3cret-token" in (left / "kubeconfig").read_text()
    res = CliRunner().invoke(main, ["request", "cleanup"])
    assert res.exit_code == 0, res.output
    assert tools.calls.count("uninstall") == before + 1 and "delete deployment/ldbench-opa" in tools.calls
    assert tools.owner == "" and not list((tools.state / "tmp").iterdir())
    calls = tools.calls
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0 and tools.calls == calls   # nothing left


def test_cleanup_leaves_the_next_run_alone(tools):
    run = _start(tools, "import time; time.sleep(60)")
    tools.wait("create configmap")
    time.sleep(0.5)
    run.kill()
    run.communicate()
    lock = json.loads((tools.state / "lock").read_text())
    lock["data"]["owner"] = "next"
    (tools.state / "lock").write_text(json.dumps(lock))
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0
    assert tools.owner == "next" and "uninstall" not in tools.calls and "replace" not in tools.calls


def test_cleanup_reports_what_it_could_not_remove(tools, monkeypatch):
    run = _start(tools, "import time; time.sleep(60)")
    tools.wait("create configmap")
    time.sleep(0.5)
    run.kill()
    run.communicate()
    monkeypatch.setenv("UNINSTALL_FAILS", "1")
    res = CliRunner().invoke(main, ["request", "cleanup"])
    assert res.exit_code != 0 and tools.owner and len(tools.notes) == 1   # the lock and a note stay
    monkeypatch.delenv("UNINSTALL_FAILS")
    monkeypatch.setattr(kube, "_process_start", lambda pid: "")   # the first cleanup ended
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0
    assert tools.owner == "" and not tools.notes


def _github_cancels(step: subprocess.Popen) -> None:
    """GitHub's runner signals the shell of the step, not what the shell started: SIGINT, SIGTERM 7.5 s later."""
    step.send_signal(signal.SIGINT)
    try:
        step.wait(1)
    except subprocess.TimeoutExpired:
        step.send_signal(signal.SIGTERM)
        step.wait(10)


@pytest.mark.parametrize("stubborn", [False, True])
def test_cleanup_of_a_cancelled_step_whose_run_goes_on(tools, monkeypatch, stubborn):
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    code = "k.helm('install', 'ldbench')\nimport signal, time\n"
    if stubborn:   # e.g. in a long call of a library
        code += "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nk._run(['helm', 'install'], None, None, True)\n"
        monkeypatch.setattr(kube, "STOP_WAIT", 1)
    script = tools.state / "run.py"
    script.write_text(RUN + code + "time.sleep(60)\n")
    step = subprocess.Popen(["bash", "-e", "-c", f"{sys.executable} {script}\ntrue"], start_new_session=True,
                            env={**os.environ, "INSTALL_SECONDS": "60" if stubborn else "0"})
    tools.wait("helm install")
    time.sleep(0.5)
    [note] = tools.notes
    pid = json.loads(note.read_text())["pid"]
    _github_cancels(step)
    assert not _gone(pid)   # nobody told it
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0 and not _gone(pid)
    monkeypatch.setenv("GITHUB_RUN_ID", "8")   # another job on the same machine
    assert CliRunner().invoke(main, ["request", "cleanup", "--stop"]).exit_code == 0 and not _gone(pid)
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    res = CliRunner().invoke(main, ["request", "cleanup", "--stop"])
    assert res.exit_code == 0, res.output
    assert _gone(pid) and _gone(int((tools.state / "pid").read_text()))
    assert "helm uninstall" in tools.calls.split("helm install")[-1] and "delete deployment/ldbench-opa" in tools.calls
    assert tools.owner == "" and not tools.notes and not list((tools.state / "tmp").iterdir())


def test_stop_is_for_ci_jobs(tools):
    res = CliRunner().invoke(main, ["request", "cleanup", "--stop"])
    assert res.exit_code != 0 and "CI job" in res.output


def test_a_ci_job_is_told_from_its_matrix_siblings(monkeypatch):
    for name in ("CI_JOB_ID", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB", "RUNNER_NAME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RUNNER_NAME", "one")   # alone it is no job
    assert kube.ci_job() == ""
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    one = kube.ci_job()
    monkeypatch.setenv("RUNNER_NAME", "two")
    assert one != kube.ci_job()


def test_a_second_signal_during_the_removal_keeps_the_lock(tools, monkeypatch):
    """The next run would start next to what is left, and nothing would know about it any more."""
    run = _start(tools, "k._left.add('OPA')\nk.helm('install', 'ldbench')\n"
                        "from pathlib import Path\nk.teardown_trino(Path('/'))\nk.remove_opa(Path('/'))",
                 UNINSTALL_SECONDS="30")
    tools.wait("helm uninstall")
    time.sleep(0.3)
    run.send_signal(signal.SIGTERM)
    out, _ = run.communicate(timeout=20)
    assert "could not be removed, so its lock stays" in out
    assert tools.owner and len(tools.notes) == 1 and not list((tools.state / "tmp").iterdir())
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0
    assert "delete deployment/ldbench-opa" in tools.calls and tools.owner == "" and not tools.notes


def test_a_damaged_note_does_not_stop_the_cleanup(tools):
    run = _start(tools, "import time; time.sleep(60)")
    tools.wait("create configmap")
    time.sleep(0.5)
    run.kill()
    run.communicate()
    folder = tools.notes[0].parent
    for name, text in (("0", "{"), ("1", "{}"), ("2", "[]")):   # before the good one
        (folder / f"{name}.json").write_text(text)
    res = CliRunner().invoke(main, ["request", "cleanup"])
    assert res.exit_code != 0 and "helm uninstall" in tools.calls and tools.owner == ""
    assert [f.name for f in tools.notes] == ["0.json", "1.json", "2.json"]


def test_a_run_killed_before_it_has_the_lock_leaves_no_kubeconfig(tools):
    code = ("import time\nfrom ldbench import kube\nkube.get({'namespace': 'bench'})\n"
            "print('there', flush=True)\ntime.sleep(60)")
    run = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert run.stdout.readline() == "there\n"
    run.kill()
    run.communicate()
    [left] = (tools.state / "tmp").iterdir()
    assert "s3cret-token" in (left / "kubeconfig").read_text()
    assert CliRunner().invoke(main, ["request", "cleanup"]).exit_code == 0
    assert not list((tools.state / "tmp").iterdir()) and not tools.notes


def test_a_run_that_is_killed_after_losing_its_lock_leaves_no_secret_and_no_helm(tools):
    """A thread that waits for Helm does not end, and Python waits for it at exit: the lock's thread exits for it."""
    run = _start(tools, """
import json, threading, time
from pathlib import Path
k.BEAT, k.GRACE = 0.2, 1
threading.Event().wait(0.1)
kube.threading.Thread(target=k._beat, daemon=True).start()   # one that uses the short times
t = threading.Thread(target=lambda: (k._run(["helm", "install"], None, None, True), time.sleep(60)))
t.start()
threading.Event().wait()   # not t.join(): Python 3.12 takes a thread whose join() was interrupted for ended
""", INSTALL_SECONDS="60")
    tools.wait("helm install")
    time.sleep(0.3)
    lock = json.loads((tools.state / "lock").read_text())
    lock.update(metadata={"resourceVersion": "99"}, data={"owner": "other", "heartbeat": "0"})
    (tools.state / "lock").write_text(json.dumps(lock))
    out, _ = run.communicate(timeout=20)
    assert run.returncode == 1 and "did not end within" in out
    assert _gone(int((tools.state / "pid").read_text())) and not list((tools.state / "tmp").iterdir())
    assert tools.owner == "other" and "uninstall" not in tools.calls


# ---------------------------------------------------------------- commands that fail


@pytest.fixture
def k(tools):
    session = kube.Kube({"namespace": "bench", "access": "service"})
    session.acquire()
    yield session
    session.close()


def test_a_log_that_is_no_text_does_not_keep_the_release(tools, k, tmp_path):
    k.teardown_trino(tmp_path)
    assert "log" in (tmp_path / "coordinator.log").read_text() and "helm uninstall" in tools.calls


def test_the_release_goes_when_its_logs_cannot_be_saved(tools, k, tmp_path):
    k.teardown_trino(tmp_path / "missing")
    assert "helm uninstall" in tools.calls
    k.remove_opa(tmp_path / "missing")
    assert "delete deployment/ldbench-opa" in tools.calls


def test_a_release_that_stays_is_reported(tools, k, monkeypatch, caplog):
    assert k.uninstall() is True and not caplog.records
    monkeypatch.setenv("UNINSTALL_FAILS", "1")
    with caplog.at_level(logging.WARNING):
        assert k.uninstall() is False
    assert "the server is gone" in caplog.text


@pytest.mark.parametrize(("error", "new"), [("Error from server (NotFound): secrets not found", True),
                                            ("Unable to connect to the server", False),
                                            ("Error from server (Forbidden)", False)])
def test_only_a_missing_secret_means_new_storage_keys(k, monkeypatch, error, new):
    with monkeypatch.context() as m:
        m.setattr(k, "kubectl", lambda *a, **kw: subprocess.CompletedProcess(a, 1, "", error))
        if new:
            assert k._stack_keys()[0] == "ldbench"
        else:
            with pytest.raises(RuntimeError, match="storage keys"):
                k._stack_keys()


# ---------------------------------------------------------------- the kubeconfig


@pytest.mark.parametrize("value", [
    "kind: Config, users: [{token: s3cret-token}]" + " " * 300 + "x", "s3cret-token" * 40, "s3cret-token\0", "s3cret-token"])
def test_a_kubeconfig_that_is_none_is_never_shown(tools, monkeypatch, value):
    if "\0" in value:
        monkeypatch.setattr(kube.os, "environ", {**os.environ, "LDBENCH_KUBECONFIG": value})
    else:
        monkeypatch.setenv("LDBENCH_KUBECONFIG", value)
    with pytest.raises(ValueError, match="LDBENCH_KUBECONFIG is neither") as e:
        kube.Kube({})
    assert "s3cret" not in str(e.value) and e.value.__cause__ is None and e.value.__context__ is None


def test_a_kubeconfig_on_one_line(tools, monkeypatch):
    text = json.dumps({"apiVersion": "v1", "users": [{"user": {"token": "s3cret-token" * 40}}]})
    for value in (text, "{apiVersion: v1, users: [" + "x" * 400 + "]}"):
        monkeypatch.setenv("LDBENCH_KUBECONFIG", value)
        session = kube.Kube({})
        assert Path(session.env["KUBECONFIG"]).read_text() == value
        session.close()


@pytest.mark.parametrize("value", ["", " \n"])
def test_an_empty_kubeconfig_is_refused(tools, monkeypatch, value):
    """A CI secret that is missing must not become ~/.kube/config or the account of the runner's pod."""
    monkeypatch.setenv("LDBENCH_KUBECONFIG", value)
    with pytest.raises(ValueError, match="set but empty"):
        kube.Kube({})


# ---------------------------------------------------------------- the engine and the workflows


@pytest.fixture
def start(k, monkeypatch):
    """Start Trino in the namespace of `k` through the engine; the test gives k.deploy_trino."""
    from ldbench.engines import get as get_engine
    from ldbench.engines import trino as engine
    from ldbench.engines.base import ResolvedTarget

    monkeypatch.setenv("LDBENCH_RUNTIME", "process")
    monkeypatch.setattr(engine.images, "pull", lambda ref: type("I", (), {"read": lambda self, p: ""})())
    monkeypatch.setattr(kube, "image_etc", lambda ref: {})
    monkeypatch.setattr(kube, "get", lambda cluster: k)

    def unreachable(url):
        raise ConnectionError(url)

    monkeypatch.setattr(engine, "_cluster_info", unreachable)
    return lambda: get_engine("trino").start(ResolvedTarget("trino", "484", "trinodb/trino:484", "484", 484), {}, {},
                                             cluster={"type": "kubernetes"})


def test_a_failed_deployment_is_removed(tools, k, start, monkeypatch):
    def fails(values):
        k.helm("install", "ldbench")
        raise RuntimeError("pods never got ready")

    monkeypatch.setattr(k, "deploy_trino", fails)
    with pytest.raises(RuntimeError, match="never got ready"):
        start()
    assert "helm uninstall" in tools.calls.split("helm install")[1]


def test_a_cancelled_run_does_not_wait_for_trino(k, start, monkeypatch):
    def cancelled(values):
        k.interrupt()
        return "http://127.0.0.1:1"

    monkeypatch.setattr(k, "deploy_trino", cancelled)
    started = time.monotonic()
    with pytest.raises(StopWaiting, match="ending"):
        start()
    assert time.monotonic() - started < 10


def test_untrusted_runs_never_get_the_kubeconfig():
    """bench-job.yml: only the step that measures and the one that cleans up have it, on trusted Kubernetes runs."""
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "bench-job.yml").read_text())
    job = flow["jobs"]["bench"]
    assert "LDBENCH_KUBECONFIG" not in json.dumps({k: v for k, v in job.items() if k != "steps"})
    steps = [s for s in job["steps"] if "KUBECONFIG" in json.dumps(s)]
    assert [s["name"] for s in steps] == ["Run", "Remove what a cancelled run left in the namespace"]
    for s in steps:
        assert s["env"]["LDBENCH_KUBECONFIG"] == ("${{ !inputs.untrusted && inputs.cluster_type == 'kubernetes' && "
                                                  "secrets.LDBENCH_KUBECONFIG || '' }}")
        assert json.dumps(s).count("KUBECONFIG") == 2
    assert steps[1]["if"] == ("always() && (inputs.cluster_type == 'kubernetes' || inputs.cluster_type == 'command') && "
                              "!inputs.untrusted")
    assert steps[1]["run"] == "uv run ldbench request cleanup --stop"
    assert steps[0]["run"].startswith("exec uv run ldbench request run ")
    # the caller passes the untrusted flag for every request nobody approved
    text = (ROOT / ".github" / "workflows" / "benchmark.yml").read_text()
    jobs = [j for j in yaml.safe_load(text)["jobs"].values() if "bench-job.yml" in str(j.get("uses"))]
    assert jobs
    for j in jobs:
        secrets = j.get("secrets") or {}
        assert secrets != "inherit"
        if j["with"].get("untrusted", True) is not False:
            assert "LDBENCH_KUBECONFIG" not in secrets, j


def test_the_gitlab_job_cleans_up_too():
    job = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text())["issue-bot"]
    assert job["after_script"] == ["ldbench request cleanup --stop"]
    assert re.search(r"after_script:", (ROOT / "src/ldbench/templates/gitlab-ci.yml").read_text())
