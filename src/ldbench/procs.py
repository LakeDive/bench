"""Long-running processes of the process runtime (util.runtime()): the stack, Trino, OPA.

Each one runs in its own session (process group) with its output in $LDBENCH_HOME/procs/<name>.log and its
pid in <name>.pid, so a later command (`ldbench stack down`, the next run) can stop what an earlier one
started, the same way containers are found by name.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

from .util import home, log

# Variables passed from the harness to engine processes; everything else (tokens, credentials) stays out of
# programs that run code under test.
_PASS_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "USER")


def _dir() -> Path:
    d = home() / "procs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_path(name: str) -> Path:
    return _dir() / f"{name}.log"


def pid_of(name: str) -> int | None:
    p = _dir() / f"{name}.pid"
    try:
        pid = int(p.read_text())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def start(name: str, cmd: list[str], env: dict[str, str] | None = None, cwd: Path | None = None) -> int:
    """Start `cmd` (stopping an earlier process of the same name) with a clean environment plus `env`."""
    import shutil

    from .engines import _child

    stop(name)
    base = {k: os.environ[k] for k in _PASS_ENV if k in os.environ}
    proc_env = {**base, **(env or {})}
    run_cmd = cmd
    if _child._can_systemd_scope():
        env_bin = shutil.which("env") or "/usr/bin/env"
        # Pass env via Popen(env=...) and unset only the systemd bus vars so secrets never appear in argv
        bus_vars = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
        unset = [k for k in bus_vars if k not in proc_env]
        proc_env = {**proc_env, **{k: os.environ[k] for k in unset if k in os.environ}}
        unset_args = [a for k in unset for a in ("-u", k)]
        run_cmd = ["systemd-run", "--user", "--scope", "-q", "--", env_bin, *unset_args, "--", *cmd]
    with open(log_path(name), "w") as out:
        p = subprocess.Popen(run_cmd, env=proc_env, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    (_dir() / f"{name}.pid").write_text(str(p.pid))
    log.info("started %s (pid %d), log %s", name, p.pid, log_path(name))
    return p.pid


def running(name: str) -> bool:
    pid = pid_of(name)
    if pid is None:
        return False
    try:   # a zombie child (exited, not reaped) counts as stopped
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def stop(name: str, timeout: float = 30) -> None:
    pid = pid_of(name)
    (_dir() / f"{name}.pid").unlink(missing_ok=True)
    if pid is None:
        return
    for sig, wait in ((signal.SIGTERM, timeout), (signal.SIGKILL, 10)):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                os.killpg(pid, 0)
            except ProcessLookupError:
                return
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            time.sleep(0.5)
    log.warning("process group %d (%s) did not exit", pid, name)


def tail(name: str, lines: int = 60) -> str:
    try:
        return "\n".join(log_path(name).read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""
