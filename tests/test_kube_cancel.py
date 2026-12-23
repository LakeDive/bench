"""Runs in a Kubernetes namespace that end badly: cancelled, killed, or with a command that fails. `kubectl` and `helm`
are small programs that keep one ConfigMap (the lock) and note what they are asked to do."""

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ldbench import kube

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
    return Tools(tmp_path)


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

