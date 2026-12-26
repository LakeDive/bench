"""The process of an engine that is a Python library, its limits, and the machine it runs on: what ldbench (_process.py)
and the service on a server of its own (_service.py) share. Only the standard library, because the service has nothing
else."""

from __future__ import annotations

try:
    import fcntl
except ImportError:
    fcntl = None
import hmac
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

MEMORY_CHECK_S = 0.01
WORKER = Path(__file__).with_name("_worker.py")
NONCE = PROOF = 32   # bytes
_SYSTEMD_SCOPE: bool | None = None


def _can_systemd_scope() -> bool:
    """Whether `systemd-run --user --scope` works here (puts the engine in its own cgroup v2)."""
    global _SYSTEMD_SCOPE
    if os.environ.get("LDBENCH_NO_SYSTEMD_SCOPE", "").strip().lower() in ("1", "true", "yes"):
        return False
    if _SYSTEMD_SCOPE is None:
        if not shutil.which("systemd-run") or not Path("/sys/fs/cgroup/cgroup.controllers").exists():
            _SYSTEMD_SCOPE = False
        else:
            try:
                r = subprocess.run(["systemd-run", "--user", "--scope", "-q", "--", "true"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
                _SYSTEMD_SCOPE = r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                _SYSTEMD_SCOPE = False
    return _SYSTEMD_SCOPE


def start(site: Path, worker: Path, workdir: Path, stderr, spill_lock: int | None = None) -> subprocess.Popen:
    """_worker.py with the engine's `worker` and the packages of `site`."""
    # nothing of this environment that the engine could use: no credentials, proxies or home directory
    worker_env = {**{k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ},
                  "HOME": str(workdir)}
    cmd = [sys.executable, "-I", "-S", str(WORKER), str(site), str(worker)]
    proc_env = worker_env
    if _can_systemd_scope():
        env_bin = shutil.which("env") or "/usr/bin/env"
        # Pass env via Popen(env=...) and unset only the systemd bus vars so no env values ever appear in argv
        proc_env = {**worker_env,
                    **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}}
        cmd = ["systemd-run", "--user", "--scope", "-q", "--", env_bin,
               "-u", "XDG_RUNTIME_DIR", "-u", "DBUS_SESSION_BUS_ADDRESS", "--", *cmd]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, cwd=workdir,
                            env=proc_env, start_new_session=True,
                            pass_fds=[] if spill_lock is None else [spill_lock])


def _memory_in_use(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as f:
            return 1024 * sum(int(line.split()[1]) for line in f if line.startswith(("RssAnon:", "RssShmem:")))
    except (OSError, ValueError):
        return 0   # it just ended


def watch_memory(proc: subprocess.Popen, limit: int, kill: Callable[[str], None]) -> None:
    """The memory limit of the process, like that of a container: what it really uses, without the pages of files
    that the system can drop. (RLIMIT_DATA and RLIMIT_AS count reserved memory, which is about twice as much.)"""
    while proc.poll() is None:
        used = _memory_in_use(proc.pid)
        if used > limit:
            kill(f"it used {used / 2**20:.0f} MiB, the limit is {limit / 2**20:.0f} MiB")
            return
        time.sleep(MEMORY_CHECK_S)


def exit_text(code: int) -> str:
    return f"signal {-code}" if code < 0 else f"exit code {code}"


def new_spill_directory(root: Path) -> tuple[Path, int]:
    """A directory for the temporary files of one process and a file descriptor that locks it. The process
    inherits the lock, so the directory is locked for as long as the process lives, even if ldbench is gone. Those
    without a lock are left from a run that was killed, and are removed here."""
    if fcntl is None:
        raise RuntimeError("fcntl is required for local engine processes")
    root.mkdir(parents=True, exist_ok=True)
    guard = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(guard, fcntl.LOCK_EX)   # nobody removes the new directory before it is locked
        for old in root.glob("spill-*"):
            try:
                fd = os.open(old, os.O_RDONLY)
            except FileNotFoundError:
                continue   # another ldbench just removed its own
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(old, ignore_errors=True)
            except BlockingIOError:
                pass   # its process runs
            finally:
                os.close(fd)
        path = Path(tempfile.mkdtemp(prefix="spill-", dir=root))
        lock = os.open(path, os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX)
        return path, lock
    finally:
        os.close(guard)


# ---------------------------------------------------------------- a server of its own
def _limits_of_cgroup() -> tuple[float, float]:
    """The CPUs and the memory that the container (or another control group) of this process may use."""
    cpus = memory = float("inf")
    try:
        with open("/proc/self/cgroup") as f:
            group = next(line.strip()[3:] for line in f if line.startswith("0::"))
    except (OSError, StopIteration):
        return cpus, memory
    root = Path("/sys/fs/cgroup")
    here = root / group.lstrip("/")
    for d in (here, *here.parents):
        try:
            quota, period = (d / "cpu.max").read_text().split()
            cpus = min(cpus, float(quota) / float(period))   # "max": no limit
        except (OSError, ValueError):
            pass
        try:
            memory = min(memory, float((d / "memory.max").read_text()))
        except (OSError, ValueError):
            pass
        if d == root:
            break
    return cpus, memory


def machine(directory: Path) -> dict:
    """What an engine can use here, and what its packages have to fit to. `directory`: where it spills."""
    cpus, memory = _limits_of_cgroup()
    available = sorted(os.sched_getaffinity(0))
    return {"cpus": available[-int(min(cpus, len(available))):] if cpus >= 1 else [],
            "memory": int(min(memory, os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))),
            "disk": shutil.disk_usage(directory).free, "python": sys.implementation.cache_tag,
            "machine": platform.machine(), "libc": list(platform.libc_ver())}


def proof(token: bytes, who: bytes, theirs: bytes, ours: bytes) -> bytes:
    """Shows that `who` (`client` or `service`) knows the token, for this one connection: both sides chose a random
    number for it. The token itself is never sent."""
    return hmac.digest(token, b"ldbench " + who + b"\0" + theirs + ours, "sha256")


def receive(conn: socket.socket, size: int, deadline: float) -> bytes:
    """Exactly `size` bytes until `deadline` (time.monotonic()), however slowly they come. Else an OSError."""
    data = b""
    while len(data) < size:
        conn.settimeout(max(deadline - time.monotonic(), 0.001))
        if not (piece := conn.recv(size - len(data))):
            raise ConnectionError("the other side closed the connection")
        data += piece
    return data


def tune(conn: socket.socket) -> None:
    """After the handshake: small messages go at once, and a machine that is gone is noticed within a minute."""
    conn.settimeout(None)
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in ((socket.TCP_KEEPIDLE, 15), (socket.TCP_KEEPINTVL, 5), (socket.TCP_KEEPCNT, 6)):
        conn.setsockopt(socket.IPPROTO_TCP, option, value)
