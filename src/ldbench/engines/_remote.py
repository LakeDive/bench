"""The client of _service.py: an engine that is a Python library, on the server of a command cluster.

`service/` in LDBENCH_CONFIG_DIR is what the scripts have to put on the server and start there; service.json in it has a
random token for this one start. The engine's packages are not in it: ldbench installed them here, checked and recorded
their hashes, and sends them to the service, which knows the hash of all of them from service.json."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import secrets
import shutil
import socket
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .. import command_cluster
from ..masking import mask_command, mask_manifests
from ..util import home, log, wait_until
from . import _child, _cpumeter, _process
from .base import ResolvedTarget

CONNECT_S = 10


class RemoteProcess(_process.Process):
    """One connection to the service: a process of the engine there."""

    def __init__(self, name: str, conn: socket.socket, lines, on_end: Callable):
        self.conn = conn
        self._begin(name, conn.makefile("wb"), lines, on_end)

    def _kill(self) -> None:
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:   # it is gone
            pass

    def _end(self) -> str:
        self._kill()
        self.conn.close()
        return "the connection to its server was lost"


class Server:
    def __init__(self, engine: str, name: str, target: ResolvedTarget, worker: Path, build: Path, workdir: Path,
                 cluster: dict, resources: dict, label: str):
        """`engine`: as in run configs, `name`: as people write it."""
        self.engine, self.name, self.target, self.worker, self.build = engine, name, target, worker, build
        self.workdir, self.cluster, self.resources, self.label = workdir, cluster, resources, label
        self.server = self
        self.token = secrets.token_bytes(32)
        self.deployed: command_cluster.Deployment | None = None
        self.address: tuple[str, int] = ("", 0)
        self.has: dict[str, Any] = {}    # what the server has: _child.machine()

    # ------------------------------------------------------------ the start
    def prepare(self) -> None:
        with tempfile.TemporaryFile(dir=home()) as build:
            self._pack(build)
            size = build.tell()
            build.seek(0)
            self._render({"token": self.token.hex(), "build_size": size,
                          "build_sha256": hashlib.file_digest(build, "sha256").hexdigest()})
            try:
                self._deploy()
            finally:
                (self.workdir / "service" / "service.json").unlink(missing_ok=True)   # the scripts are done with it
            self._check_server()
            if not self.has["build"]:
                build.seek(0)
                self._send_build(build, size)

    def _pack(self, out) -> None:
        with tarfile.open(fileobj=out, mode="w", dereference=True) as tar:   # else files with the same content are links
            tar.add(self.build, arcname=".", filter=lambda x: None if x.name.endswith("/__pycache__") else x)

    def _render(self, settings: dict) -> None:
        folder = self.workdir / "service"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, mode=0o700)
        for file in (Path(__file__).with_name("_service.py"), Path(_child.__file__), Path(_cpumeter.__file__),
                     _child.WORKER, self.worker):
            shutil.copyfile(file, folder / file.name)
        with open(os.open(folder / "service.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump(settings, f)

    def _deploy(self) -> None:
        for f in ("deployment.yaml", "coordinator-url"):   # written by the scripts
            (self.workdir / f).unlink(missing_ok=True)
        self.deployed = command_cluster.start(self.cluster, {
            "LDBENCH_ENGINE": self.engine, "LDBENCH_IMAGE": "", "LDBENCH_LABEL": self.label,
            "LDBENCH_VERSION": self.target.version, "LDBENCH_CONFIG_DIR": str(self.workdir),
            "LDBENCH_PYTHON": f"{sys.version_info[0]}.{sys.version_info[1]}",
            **command_cluster.sizes(self.cluster, self.resources)}, self.label)
        url = urlsplit(self.deployed.url())
        if url.scheme != "http":
            raise ValueError(f"the address of the {self.name} service must start with http://: only its host and port are "
                             "used, and the connection is not encrypted")
        self.address = url.hostname, url.port or 80

        def ready() -> bool:
            conn, _, self.has = self.connect()
            conn.close()
            return True

        # the service of the configuration before does not know the new token, so it is never taken for this one
        wait_until(ready, float(self.cluster.get("startup_timeout", 300)), interval=1,
                   what=f"the {self.name} service")

    def _check_server(self) -> None:
        ours = {"python": sys.implementation.cache_tag, "machine": platform.machine(), "libc": platform.libc_ver()[0]}
        theirs = {**self.has, "libc": self.has["libc"][0]}
        if wrong := [f"{k} {theirs[k] or 'unknown'} instead of {v or 'unknown'}" for k, v in ours.items() if theirs[k] != v]:
            raise ValueError(f"the packages of {self.name} that are installed here do not run on its server, which has "
                             f"{', '.join(wrong)}: start the service with the same version of Python (LDBENCH_PYTHON)")
        needs = [min(tuple(map(int, x)) for x in found) for wheel in (self.target.source or {}).get("wheels") or {}
                 if (found := re.findall(r"manylinux_(\d+)_(\d+)", wheel))]
        if theirs["libc"] == "glibc" and needs and max(needs) > tuple(map(int, self.has["libc"][1].split("."))):
            raise ValueError(f"{self.name} needs glibc {'.'.join(map(str, max(needs)))} or newer, its server has "
                             f"{self.has['libc'][1]}")
        memory = self.resources.get("memory")
        if memory and _process.memory_bytes(memory) > self.has["memory"]:
            raise ValueError(f"resources.memory is {memory}, but the {self.name} server has only "
                             f"{self.has['memory'] / 2**30:.1f} GiB")

    def _send_build(self, build, size: int) -> None:
        log.info("sending %s %s to its server (%.0f MB)", self.name, self.target.version, size / 1e6)
        conn, lines, _ = self.connect()
        with conn, lines:
            conn.sendall(json.dumps({"op": "build", "id": 0, "size": size}).encode() + b"\n")
            try:
                conn.sendfile(build)
            except OSError:   # refused: the answer says why
                pass
            answer = json.loads(lines.readline() or '{"ok": false, "error": "the connection was lost"}')
        if not answer["ok"]:
            raise RuntimeError(f"the {self.name} server did not take the build: {answer['error']}")

    # ------------------------------------------------------------ connections
    def connect(self) -> tuple[socket.socket, Any, dict]:
        """A connection after the handshake, its lines, and what the server has."""
        try:
            conn = socket.create_connection(self.address, CONNECT_S)
            try:
                deadline, ours = time.monotonic() + CONNECT_S, secrets.token_bytes(_child.NONCE)
                theirs = _child.receive(conn, _child.NONCE, deadline)
                conn.sendall(ours + _child.proof(self.token, b"client", theirs, ours))
                shown = _child.receive(conn, _child.PROOF, deadline)
                if not secrets.compare_digest(shown, _child.proof(self.token, b"service", ours, theirs)):
                    raise ConnectionError("the server does not know the token of this start")
                _child.tune(conn)
                lines = conn.makefile("rb", buffering=2**20)
                return conn, lines, json.loads(lines.readline())
            except BaseException:
                conn.close()
                raise
        except (OSError, ValueError) as e:   # without the address, which would be published
            raise RuntimeError(f"cannot reach the {self.name} service on its server: {type(e).__name__}"
                               + (f" ({e.strerror or e})" if isinstance(e, OSError) else "")) from None

    def process(self, on_end: Callable) -> RemoteProcess:
        conn, lines, _ = self.connect()
        return RemoteProcess(self.name, conn, lines, on_end)

    def cpu_sample(self) -> dict[str, Any]:
        """Read-only cgroup v2 CPU sample from `_service.py` on a short separate connection."""
        conn, lines, _ = self.connect()
        with conn, lines:
            conn.settimeout(5.0)
            conn.sendall(b'{"op": "cpu", "id": 0}\n')
            line = lines.readline(65536)
            if not line:
                return {"ok": False, "role": "engine", "name": self.name.lower(),
                        "error": "remote service closed without answering cpu sample"}
            return json.loads(line)

    @staticmethod
    def message(request: dict, memory: int | None) -> dict:
        """The worker's start(), as the service takes it: it knows its own directories."""
        return {**request, "cpus": request.get("cpus"), "memory": memory,
                "extensions": [Path(x).name for x in request.get("extensions") or []]}

    # ------------------------------------------------------------ what the engine asks its place
    def cpu_ids(self, count: Any, engine: str) -> list[int]:
        return _process.cpu_ids(count, engine, self.has["cpus"])

    def machine_memory(self) -> int:
        return self.has["memory"]

    def spill_limit(self, memory: int | None) -> int:
        return _process._spill_limit(memory or self.has["memory"], self.has["disk"])

    def describe(self) -> dict[str, Any]:
        """For effective_config, in place of what is said about an engine on this machine."""
        applied = self.workdir / "deployment.yaml"
        return {"client": "network",
                "cluster": {"type": "command", "workers": 0, "nodes": 1, "deploy": mask_command(self.cluster["deploy"]),
                            "restarted": bool(self.deployed.restarted_at)},
                "server": {"cpus": len(self.has["cpus"]), "memory_gb": math.floor(self.has["memory"] / 2**30)},
                **({"deployment": mask_manifests(applied.read_text())} if applied.exists() else {})}

    # ------------------------------------------------------------ the end
    def release(self) -> None:
        if self.deployed:
            self.deployed.release()

    def close(self) -> None:
        if self.deployed:
            self.deployed.close()
