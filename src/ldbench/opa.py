"""An OPA server with the benchmark's policy beside an engine, on every type of cluster that ldbench starts. For
engines whose access control asks OPA; one that enforces the benchmark's rules itself needs none of this.

    server = opa.start(policy, cluster, workdir)     # server.url goes into the engine's configuration
    ...                                              # start the engine
    server.expect_asked(lambda: session.execute("SELECT 1"))
    server.request_count(), server.memory_bytes(), server.cpu_targets()     # for the hooks of RunningEngine
    server.stop()                                    # after the engine

On a command cluster the profile's scripts start OPA, because only they know the servers. The profile says where the
engine finds it, and with that also that its scripts can do it:

    cluster:
      type: command
      opa_url: http://127.0.0.1:8181    # as the engine sees it: on the server of its coordinator

ldbench writes the policy to $LDBENCH_CONFIG_DIR/opa/policy.rego, and the engine adds two steps to its own:

    deployed = command_cluster.start(cluster, {**env, **server.env}, label)     # LDBENCH_OPA_IMAGE: start OPA too
    server.wait(deployed)                            # the scripts wrote where ldbench can read OPA's metrics

OPA is part of the deployment: `restart` replaces or removes it with the engine, `teardown` removes it, also after a
deploy that failed.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from . import command_cluster, images, kube, procs
from .stack import NETWORK
from .util import StopWaiting, is_offline, log, mirrored, run, runtime, wait_until

IMAGE = os.environ.get("LDBENCH_OPA_IMAGE") or mirrored("openpolicyagent/opa:1.5.1")
CONTAINER = "ldbench-opa"
PROCESS_PORT = 18182   # of the process runtime (18181 is the catalog)


class Server:
    def __init__(self, kind: str, workdir: Path, url: str = ""):
        self.kind = kind                      # type of the cluster it runs on
        self.workdir = workdir
        self.url = url                        # as the engine reaches it
        self.metrics_url: str | None = None   # as ldbench reaches it; None: no numbers
        self.env: dict[str, str] = {}         # command: for the scripts
        self._kube: Any = None
        self._memory: int | None = None

    # ------------------------------------------------------------ start and stop
    def _start(self, policy: Path, cluster: dict) -> None:
        if self.kind == "kubernetes":
            self._kube = kube.get(cluster)
            self.url, self.metrics_url = self._kube.deploy_opa(IMAGE, policy.read_text())
            return
        policy_dir = self.workdir / "opa"
        shutil.rmtree(policy_dir, ignore_errors=True)
        policy_dir.mkdir(parents=True)
        shutil.copy(policy, policy_dir / "policy.rego")
        if self.kind == "command":
            self.url = cluster["opa_url"].rstrip("/")
            self.env = {"LDBENCH_OPA_IMAGE": IMAGE}
            (self.workdir / "opa-metrics-url").unlink(missing_ok=True)   # written by the scripts
        elif self.kind == "process":
            self._start_process(policy_dir)
        else:
            self._start_container(policy_dir)

    def _start_process(self, policy_dir: Path) -> None:
        """The binary of the image on a loopback port."""
        self.url = f"http://127.0.0.1:{PROCESS_PORT}"
        self.metrics_url = f"{self.url}/metrics"
        procs.start(CONTAINER, [str(images.pull(IMAGE).path("/opa")), "run", "--server",
                                f"--addr=127.0.0.1:{PROCESS_PORT}", "--log-level=error",
                                str(policy_dir / "policy.rego")], cwd=policy_dir)

        def ready() -> bool:
            if not procs.running(CONTAINER):
                raise StopWaiting("OPA exited:\n" + procs.tail(CONTAINER))
            return requests.get(f"{self.url}/health", timeout=2).ok

        wait_until(ready, 60, interval=1, what="OPA server")

    def _start_container(self, policy_dir: Path) -> None:
        from .engines.trino.target import ensure_image

        if run(["docker", "network", "inspect", NETWORK], capture=True, check=False).returncode != 0:
            run(["docker", "network", "create", NETWORK], capture=True)
        run(["docker", "rm", "-f", CONTAINER], capture=True, check=False)
        ensure_image(IMAGE)
        pull_flag = ["--pull=never"] if is_offline() else []
        run(["docker", "run", "-d", *pull_flag, "--name", CONTAINER, "--hostname", CONTAINER,
             "--network", NETWORK, "-p", "127.0.0.1::8181", "-v", f"{policy_dir}:/policy:ro", IMAGE,
             "run", "--server", "--addr=0.0.0.0:8181", "--log-level=error", "/policy/policy.rego"], capture=True)

        def ready() -> bool:
            r = run(["docker", "exec", CONTAINER, "/opa", "eval", "-f", "raw", "1"], capture=True, check=False)
            if run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER], capture=True,
                   check=False).stdout.strip() == "false":
                raise RuntimeError("OPA exited:\n" + (run(["docker", "logs", CONTAINER], capture=True,
                                                          check=False).stdout or ""))
            return r.returncode == 0

        wait_until(ready, 60, interval=1, what="OPA server")
        self.url = f"http://{CONTAINER}:8181"
        port = run(["docker", "port", CONTAINER, "8181/tcp"], capture=True, check=False).stdout or ""
        m = re.search(r"127\.0\.0\.1:(\d+)", port)   # a free port on the host
        self.metrics_url = f"http://127.0.0.1:{m.group(1)}/metrics" if m else None

    def wait(self, deployed: command_cluster.Deployment) -> None:
        """Command cluster, after the deploy: until ldbench can read the metrics of the OPA that the scripts started."""
        url = command_cluster.reported_url(self.workdir, "opa-metrics-url")
        if not url:
            raise RuntimeError("the cluster's scripts wrote no http(s) address to $LDBENCH_CONFIG_DIR/opa-metrics-url: "
                               "they have to start OPA beside the engine when LDBENCH_OPA_IMAGE is set")
        self.metrics_url = deployed.opa_metrics_url = url
        wait_until(lambda: memory_in(self._metrics()) is not None, 60, interval=1,
                   what="the metrics of OPA at the address in opa-metrics-url")

    def stop(self) -> None:
        """Remove it. On a command cluster it goes with the deployment."""
        if self.kind == "docker":
            (self.workdir / f"{CONTAINER}.log").write_text(
                run(["docker", "logs", CONTAINER], capture=True, check=False).stdout or "")
            run(["docker", "rm", "-f", CONTAINER], capture=True, check=False)
        elif self.kind == "process":
            procs.stop(CONTAINER)
            if procs.log_path(CONTAINER).exists():
                shutil.copy(procs.log_path(CONTAINER), self.workdir / f"{CONTAINER}.log")
        elif self.kind == "kubernetes" and self._kube:
            self._kube.remove_opa(self.workdir)

    # ------------------------------------------------------------ what it did
    def _metrics(self) -> str:
        r = requests.get(self.metrics_url, timeout=10)
        r.raise_for_status()
        return r.text

    def request_count(self) -> int | None:
        """Policy queries it has answered so far (its v1/data requests), None when unreadable. The runner reads it
        before and after a query; the difference is the query's `opa_requests`."""
        if not self.metrics_url:
            return None
        try:
            text = self._metrics()
        except requests.RequestException:
            return None
        self._memory = memory_in(text)
        return requests_in(text)

    def memory_bytes(self) -> int | None:
        """The memory it had taken from its server at the last request_count()."""
        return self._memory

    def expect_asked(self, statement: Callable[[], Any]) -> None:
        """RuntimeError when the engine runs `statement` without asking OPA: its scripts left out a part of the
        configuration, and it would be measured, and answer, without access control."""
        before = self.request_count() or 0
        statement()
        if (self.request_count() or 0) <= before:
            raise RuntimeError("the engine answers without asking OPA: the cluster's scripts have to give it all of the "
                               "access control configuration in $LDBENCH_CONFIG_DIR")

    def cpu_targets(self) -> list[dict[str, Any]]:
        """For RunningEngine.cpu_targets(). On a command cluster OPA has a line in `cpu-meters`."""
        if self.kind == "docker":
            return [{"name": CONTAINER, "role": "sidecar", "docker": CONTAINER}]
        if self.kind == "process":
            return [{"name": CONTAINER, "role": "sidecar", "pid": lambda: procs.pid_of(CONTAINER)}]
        return []


def start(policy: str | Path, cluster: dict | None, workdir: Path) -> Server:
    """An OPA server with the Rego file `policy`, ready for requests. On a command cluster only what the scripts need
    to start it. ValueError when it cannot run on `cluster`."""
    kind = (cluster or {}).get("type", "docker")
    if kind == "docker" and runtime() == "process":
        kind = "process"
    if kind not in ("docker", "process", "kubernetes", "command"):
        raise ValueError(f"access control with OPA cannot run on a cluster of the type {kind}")
    if kind == "command" and not cluster.get("opa_url"):
        raise ValueError("access control with OPA needs `opa_url` in the section of a command cluster: the address at "
                         "which the engine finds the OPA that the scripts start beside it")
    server = Server(kind, workdir)
    try:
        server._start(Path(policy), cluster or {})
    except BaseException:   # half-way: nothing stays
        server.stop()
        raise
    log.info("OPA %s with %s%s", IMAGE, Path(policy).name,
             ", started by the cluster's scripts" if kind == "command" else "")
    return server


def requests_in(metrics: str) -> int | None:
    """Sum of OPA's `http_request_duration_seconds_count` over the policy data API (all status codes)."""
    total, found = 0, False
    for line in metrics.splitlines():
        if line.startswith("http_request_duration_seconds_count{") and 'handler="v1/data"' in line:
            total += int(float(line.rsplit(" ", 1)[1]))
            found = True
    return total if found else None


def memory_in(metrics: str) -> int | None:
    m = re.search(r"^go_memstats_sys_bytes (\S+)$", metrics, re.MULTILINE)
    return int(float(m[1])) if m else None
