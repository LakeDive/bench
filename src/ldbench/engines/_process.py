"""What engines that are a Python library share: the package, installed per version, and the process that runs it.

An engine that is a library shares its memory and its crashes with whoever loads it. So it runs in a child process
(_worker.py and the engine's own worker.py) that gets the CPUs and the memory of `resources`, and the times are measured
there. All sessions of a configuration are in one process. When it ends (too much memory, a crash), the statements that
run at that moment fail, and the next statement starts a new one.
"""

from __future__ import annotations

import datetime as dt
import decimal
import fcntl
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import requests
from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename

from .. import stack
from ..util import home, log, read_json, write_json
from .base import ResolvedTarget, StatementResult, build_hashes

PYPI = "https://pypi.org"
MEMORY_CHECK_S = 0.01
SPILL_SHARE = 10           # default limit of the spill files: this many times the memory ...
DISK_SHARE = 0.9           # ... or this share of the free disk, whichever is less
CANCEL_GRACE_S = 20        # a cancelled statement that still runs after this ends with its process
WORKER = Path(__file__).with_name("_worker.py")
SIZE = re.compile(r"\d+(\.\d+)?\s?([KMGT]i?B|B)", re.IGNORECASE)
RELEASE = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")

_install_lock = threading.Lock()


# ---------------------------------------------------------------- packages
def fetch(url: str, timeout: float) -> requests.Response:
    """GET, up to three times when the connection breaks. An answer that is an error is not asked for again."""
    for wait in (2, 10, None):
        try:
            r = requests.get(url, timeout=timeout)
            break
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            if wait is None:
                raise
            log.warning("%s: %s; trying again in %d s", url, type(e).__name__, wait)
            time.sleep(wait)
    r.raise_for_status()
    return r


def _pypi(path: str) -> dict:
    return fetch(f"{PYPI}/pypi/{path}/json", timeout=60).json()


def latest_release(package: str) -> str:
    return _pypi(package)["info"]["version"]


def _wheel(package: str, version: str) -> dict:
    """PyPI's entry of the wheel for this Python and machine."""
    wheels = {tag: f for f in _pypi(f"{package}/{version}")["urls"] if f["packagetype"] == "bdist_wheel"
              for tag in parse_wheel_filename(f["filename"])[3]}
    found = next((wheels[tag] for tag in sys_tags() if tag in wheels), None)
    if not found:
        raise ValueError(f"PyPI has no wheel of {package} {version} for this Python and machine")
    return found


def check_hash(name: str, sha256: str, recorded: dict[str, str] | None) -> None:
    """Before a file is used. `recorded`: build_hashes() of the measured build, None for any build."""
    if recorded is not None and recorded.get(name) != sha256:
        raise ValueError(f"{name} is not the file that was measured" if name in recorded else
                         f"the result does not have the hash of {name}")


def install_wheels(site: Path, packages: dict[str, str],
                   recorded: dict[str, str] | None = None) -> dict[str, str]:
    """Installs exactly these versions into `site`: wheels from PyPI, whatever index the environment configures, and
    nothing they depend on. Returns {file name: SHA-256}."""
    hashes = {}
    with tempfile.TemporaryDirectory(dir=site.parent) as d:
        for package, version in packages.items():
            wheel = _wheel(package, version)
            r = fetch(wheel["url"], timeout=300)
            sha256 = hashlib.sha256(r.content).hexdigest()
            if sha256 != wheel["digests"]["sha256"]:
                raise ValueError(f"{wheel['filename']} is not the file that PyPI announces")
            check_hash(wheel["filename"], sha256, recorded)
            Path(d, wheel["filename"]).write_bytes(r.content)
            hashes[wheel["filename"]] = sha256
        p = subprocess.run(["uv", "pip", "install", "--no-config", "--no-index", "--no-deps", "--python", sys.executable,
                            "--target", str(site), *(str(Path(d, name)) for name in hashes)],
                           check=False, capture_output=True, text=True)
    if p.returncode:
        raise ValueError(f"cannot install {', '.join(hashes)}: {p.stderr.strip()[-1000:]}")
    return hashes


def install_build(target: Path, fill: Callable[[Path], dict], recorded: dict[str, str] | None = None) -> dict:
    """The build in the directory `target`: its build.json, which says what was installed from where, with hashes. When
    there is none, `fill` installs it into another directory and returns what build.json says. A build without
    exactly the `recorded` hashes is refused."""
    with _install_lock:
        if not (target / "build.json").exists():
            log.info("installing %s %s", target.parent.name, target.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix="install-", dir=target.parent))
            try:
                write_json(tmp / "build.json", fill(tmp))
                try:
                    tmp.rename(target)
                except OSError:   # another ldbench installed it meanwhile
                    if not (target / "build.json").exists():
                        raise
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        build = read_json(target / "build.json")
    if recorded is not None and build_hashes(build) != recorded:
        raise ValueError(f"{target.parent.name} {target.name} on this machine is not the build that was "
                         "measured")
    return build


# ---------------------------------------------------------------- what a run config and the stack may ask for
def checked_settings(engine: str, known: dict[str, Any], config: dict[str, Any]) -> dict[str, str]:
    """`config` as texts. `known`: the settings a run config may change, with the values they take: bool, int, or a
    regular expression (SIZE, or names)."""
    out = {}
    for name, value in config.items():
        kind = known.get(name)
        if kind is None:
            raise ValueError(f"the {engine} setting {name!r} cannot be changed by a run config; available: "
                             f"{', '.join(sorted(known))}")
        if kind is bool:
            ok = isinstance(value, bool)
        elif kind is int:
            ok = isinstance(value, int) and not isinstance(value, bool)
        else:
            ok = isinstance(value, str) and kind.fullmatch(value) is not None
        if not ok:
            what = {bool: "true or false", int: "a number", SIZE: "a size such as 2GB"}.get(kind, "names, a,b")
            raise ValueError(f"the {engine} setting {name} takes {what}, not {value!r}")
        out[name] = str(value).lower() if kind is bool else str(value)
    return out


def check_start(engine: str, overrides: dict, cluster: dict | None = None,
                catalogs: tuple[str, ...] = ("iceberg",), access_control: dict | None = None) -> None:
    """Refuses what no engine in a process of the harness's machine has."""
    cluster = cluster or {}
    if cluster.get("type", "docker") not in ("docker", "process") or int(cluster.get("workers") or 0):
        raise ValueError(f"{engine} runs on this machine as a single node: no workers, no command or external cluster")
    if access_control or set(catalogs) != {"iceberg"}:
        raise ValueError(f"{engine} has no access control and only the iceberg catalog")
    wrong = sorted(k for k, v in overrides.items() if v and k != "config")
    if wrong:
        raise ValueError(f"{engine} has no {', '.join(wrong)} settings; its settings go under `config`")
    if not hasattr(os, "sched_setaffinity"):
        raise ValueError(f"{engine} needs Linux here, for the limits of its process")


def storage(engine: str) -> dict[str, Any]:
    """The catalog and the storage as this machine reaches them, with the engines' keys. The stack is read now: a
    Kubernetes cluster section chooses it during the run."""
    s = stack.STACK
    access, secret = ((s.access_key, s.secret_key) if s.engine_access_key is None else
                      (s.engine_access_key, s.engine_secret_key))
    if not access:
        raise ValueError(f"{engine} cannot use the AWS credential chain here: give engines a key pair of their own "
                         "(LDBENCH_S3_ENGINE_ACCESS_KEY, LDBENCH_S3_ENGINE_SECRET_KEY)")
    return {"uri": s.catalog_uri_host, "s3_endpoint": s.s3_endpoint_host, "access_key": access, "secret_key": secret,
            "region": s.region, "path_style": s.path_style}


# ---------------------------------------------------------------- limits
def memory_bytes(size: Any) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([bkmgt]?)b?", str(size).strip().lower())
    value = int(float(m[1]) * 1024 ** "bkmgt".index(m[2] or "b")) if m else 0
    if not value:
        raise ValueError(f"resources.memory must be a size such as 4g, not {size!r}")
    return value


def cpu_ids(count: Any, engine: str) -> list[int]:
    available = sorted(os.sched_getaffinity(0))
    n = float(count)
    if not n.is_integer() or not 1 <= n <= len(available):
        raise ValueError(f"{engine} runs on whole CPUs of this machine, 1 to {len(available)}, not {count}")
    return available[-int(n):]


def machine_memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def spill_limit(memory: int | None) -> int:
    return min(SPILL_SHARE * (memory or machine_memory()), int(shutil.disk_usage(home()).free * DISK_SHARE))


def _memory_in_use(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as f:
            return 1024 * sum(int(line.split()[1]) for line in f if line.startswith(("RssAnon:", "RssShmem:")))
    except (OSError, ValueError):
        return 0   # it just ended


def _new_spill_directory(root: Path) -> tuple[Path, int]:
    """A directory for the temporary files of one process and a file descriptor that locks it. The process
    inherits the lock, so the directory is locked for as long as the process lives, even if ldbench is gone. Those
    without a lock are left from a run that was killed, and are removed here."""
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


# ---------------------------------------------------------------- the process
class ProcessEnded(RuntimeError):
    """The process ended before it answered. `error_kind` as in base.ERROR_KINDS."""

    error_kind: str | None = None


class Process:
    """The engine `name` in a process of its own: `worker` with the packages of `site`. Any thread may ask; the
    answers to several come in any order."""

    def __init__(self, name: str, worker: Path, site: Path, workdir: Path, memory: int | None = None,
                 spill_lock: int | None = None, on_end: Callable[[Process, str], None] = lambda process, why: None):
        """`on_end` is told why the process ended, before the statements that it ended fail; not after stop()."""
        self.name, self.on_end = name, on_end
        # nothing of the harness's environment that the engine could use: no credentials, proxies or home directory
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
        with open(workdir / f"{name.lower()}.log", "ab") as err:
            self.proc = subprocess.Popen([sys.executable, "-I", "-S", str(WORKER), str(site), str(worker)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=workdir,
                                         env={**env, "HOME": str(workdir)}, start_new_session=True,
                                         pass_fds=[] if spill_lock is None else [spill_lock])
        self.ended = False
        self._ids = itertools.count(1)
        self._waiting: dict[int, tuple[Future, int | None]] = {}   # request -> (its answer, its session)
        self._cancelled: set[int] = set()
        self._lock = threading.Lock()        # of the four above
        self._send_lock = threading.Lock()
        self._why: str | None = None
        self._fault: int | None = None
        self._stopped = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        if memory:
            threading.Thread(target=self._watch_memory, args=(memory,), daemon=True).start()

    def _watch_memory(self, limit: int) -> None:
        """The memory limit of the process, like that of a container: what it really uses, without the pages of files
        that the system can drop. (RLIMIT_DATA and RLIMIT_AS count reserved memory, which is about twice as much.)"""
        while self.proc.poll() is None:
            used = _memory_in_use(self.proc.pid)
            if used > limit:
                self.kill(f"it used {used / 2**20:.0f} MiB, the limit is {limit / 2**20:.0f} MiB")
                return
            time.sleep(MEMORY_CHECK_S)

    def _read(self) -> None:
        for line in self.proc.stdout:
            if not line.endswith(b"\n"):
                break
            answer = json.loads(line)
            if why := answer.get("end"):   # the worker cannot go on, and all who wait hear it below
                self.kill(why, self._waiting[answer["id"]][1])
                continue
            with self._lock:
                future, _ = self._waiting.pop(answer.pop("id"))
            future.set_result(answer)
        self.proc.kill()
        code = self.proc.wait()
        text = f"the {self.name} process ended: " + (
            self._why or (f"signal {-code}" if code < 0 else f"exit code {code}"))
        if not self._stopped:
            self.on_end(self, text)
        with self._lock:
            self.ended = True
            waiting, self._waiting = self._waiting, {}
        for request, (future, session) in waiting.items():
            e = ProcessEnded(text)
            if request in self._cancelled:
                e.error_kind = "cancelled"
            elif len(waiting) > 1 or self._fault not in (None, session):   # which of several ended it is not known
                e.error_kind = "engine_restarted"
            future.set_exception(e)

    def _write(self, message: dict) -> None:
        try:
            with self._send_lock:
                self.proc.stdin.write(json.dumps(message).encode() + b"\n")
                self.proc.stdin.flush()
        except (OSError, ValueError):   # it ended, and _read() tells those who wait
            pass

    def send(self, op: str, session: int | None = None, **message) -> Future:
        """The answer to come, for result()."""
        future: Future = Future()
        with self._lock:
            if self.ended:
                e = ProcessEnded(f"the {self.name} process ended")
                e.error_kind = "engine_restarted"
                raise e
            request = next(self._ids)
            self._waiting[request] = future, session
        self._write({"op": op, "id": request, "session": session, **message})
        return future

    def ask(self, op: str, session: int | None = None, **message) -> dict:
        return result(self.send(op, session, **message))

    def cancel(self, session: int | None) -> None:
        """Stops the statement of the session. None: the start, which ends only with the process."""
        with self._lock:
            requests = [r for r, (_, s) in self._waiting.items() if s == session and r not in self._cancelled]
            self._cancelled.update(requests)

        def give_up() -> None:
            with self._lock:
                still_runs = not self._waiting.keys().isdisjoint(requests)
            if still_runs:
                self.kill(f"{'the start' if session is None else 'a statement'} still ran {CANCEL_GRACE_S} s after it "
                          "was cancelled", session)

        for r in requests:
            if session is not None:
                self._write({"op": "cancel", "id": r, "session": session})
            timer = threading.Timer(CANCEL_GRACE_S, give_up)
            timer.daemon = True
            timer.start()

    def kill(self, why: str, session: int | None = None) -> None:
        """`session`: the one that is the reason, if that is known. Statements of others fail as `engine_restarted`."""
        if self._why is None:
            self._fault, self._why = session, why
        self.proc.kill()

    def stop(self) -> None:
        self._stopped = True
        self.kill("it was stopped")   # nothing to save: the tables are read-only and the rest is in memory
        self._reader.join()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def result(answer: Future, timeout: float | None = None) -> dict:
    out = answer.result(timeout)
    if not out.pop("ok"):
        e = RuntimeError(out["error"])
        e.error_kind = out.get("error_kind")
        raise e
    return out


def _cancelled() -> RuntimeError:
    e = RuntimeError("the statement was cancelled")
    e.error_kind = "cancelled"
    return e


_DECODE = {"decimal": decimal.Decimal, "date": dt.date.fromisoformat, "datetime": dt.datetime.fromisoformat,
           "time": dt.time.fromisoformat, "interval": lambda parts: dt.timedelta(*parts), "bytes": bytes.fromhex,
           "list": lambda items: [_decode(x) for x in items], "row": lambda items: tuple(map(_decode, items)),
           "map": lambda items: {_decode(k): _decode(v) for k, v in items}}


def _decode(cell: Any) -> Any:
    """The other way of _worker.encode."""
    if isinstance(cell, dict):
        (kind, content), = cell.items()
        return _DECODE[kind](content)
    return cell


# ---------------------------------------------------------------- the running engine
class ProcessSession:
    def __init__(self, running: RunningProcess, key: int, schema: str | None):
        self.running, self.key, self.schema = running, key, schema
        self.process: Process | None = None    # the one in which this session is open
        self.known_to: Process | None = None   # the one that was asked to open it, and has to close it
        self.closed = False
        self._lock = threading.Lock()          # of `closed`, `cancelled` and `_busy`
        self.cancelled = False         # the statement that runs
        self._busy = False

    def check(self) -> None:
        if self.cancelled:
            raise _cancelled()
        if self.closed:
            raise RuntimeError(f"the {self.running.name} session is closed")

    def send(self, process: Process, op: str, key: int | None, **message) -> Future:
        """Nothing is sent after a cancel or a close, and they see what was sent before."""
        with self._lock:
            self.check()
            if op == "open":
                self.known_to = process
            return process.send(op, key, **message)

    def _ask(self, op: str, **message) -> dict:
        with self._lock:
            self._busy, self.cancelled = True, False
        try:
            return result(self.send(self.running.ready(self), op, self.key, **message))
        finally:
            with self._lock:
                self._busy = False

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        """`wall_ms` is measured in the engine's process, from the call until all rows are Python values, or with
        `fetch=False` are counted; the way of the rows from there to the harness is not part of it."""
        r = self._ask("execute", sql=sql, fetch=fetch)
        rows = [tuple(map(_decode, row)) for row in r["rows"] or []] if fetch else None
        return StatementResult(rows, r["columns"], None, r["wall_ms"], r["stats"], r["row_count"])

    def explain(self, sql: str) -> str:
        return self._ask("explain", sql=sql)["text"]

    def profile(self, sql: str) -> dict:
        """What the worker's `profile` returns, for the engine's own query_profile()."""
        return self._ask("profile", sql=sql)

    def cancel(self) -> None:
        with self._lock:
            if self._busy:
                self.cancelled = True
                self.running.cancel(self)

    def close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self.closed = True
        self.cancel()
        self.running.close(self)


class RunningProcess:
    """A started engine: one process for all sessions, and another one when it ended."""

    session_class = ProcessSession

    def __init__(self, target: ResolvedTarget, name: str, worker: Path, site: Path, workdir: Path, request: dict,
                 resources: dict, memory: int | None):
        """`request`: what the worker's start() gets, also after a restart."""
        self.target, self.name, self.worker, self.site = target, name, worker, site
        self.workdir, self.request, self.memory = workdir, request, memory
        self.process: Process | None = None
        self.spill: Path | None = None
        self.stopped = False
        self._keys = itertools.count(1)
        self._changed = threading.Condition()      # of all below; never held while a process starts or ends
        self._starter: ProcessSession | None = None   # it ends the process and starts the next one
        self._started: Process | None = None       # the process once it is ready
        self._open: set[ProcessSession] = set()    # the sessions that the process has heard of
        self._schemas: set[str | None] = set()     # of all its sessions so far
        self._left_behind = False                  # one of them could not clean up
        self._restarts: list[str] = []
        info = self._start()
        try:
            self.effective_config: dict[str, Any] = {
                **self.describe(info), "client": "in-process", "resources": resources,
                "cluster": {"type": "process", "workers": 0, "nodes": 1},
                "restarts": self._restarts,   # why the process was started again; the caches are cold after that
            }
        except BaseException:
            self.stop()
            raise

    def describe(self, info: dict) -> dict[str, Any]:
        """What the engine adds to effective_config, from the answer of the worker's start()."""
        return {"settings": info["settings"]}

    def _start(self, session: ProcessSession | None = None) -> dict:
        """`session`: the one whose cancel ends the start."""
        self.spill, lock = _new_spill_directory(home() / self.name.lower())
        try:
            self.process = Process(self.name, self.worker, self.site, self.workdir, self.memory, lock, self._ended)
        finally:
            os.close(lock)   # the process has its own copy
        try:
            if self.stopped:
                raise RuntimeError(f"{self.name} was stopped")
            message = {**self.request, "temp_directory": str(self.spill)}
            info = result(session.send(self.process, "start", None, **message) if session else
                          self.process.send("start", **message))
        except BaseException:
            self._end()
            raise
        self._started = self.process
        return info

    def _ended(self, process: Process, why: str) -> None:
        if process is self._started:   # else _start() raises it
            log.warning("%s; the next statement starts a new one", why)
            self._restarts.append(why)

    def _end(self) -> None:
        if self.process:
            self.process.stop()
        with self._changed:
            self.process, self._left_behind = None, False
            self._open.clear()
            self._schemas.clear()
        if self.spill:
            shutil.rmtree(self.spill, ignore_errors=True)

    def _usable(self, session: ProcessSession) -> bool:
        return self.process is not None and not self.process.ended and (
            bool(self._open) or not (self._left_behind or self._schemas - {session.schema}))

    def ready(self, session: ProcessSession) -> Process:
        """The process, started when there is none, with the session open in it. One session starts it, the others
        wait. Each stops waiting when it is cancelled or closed."""
        while True:
            try:
                with self._changed:
                    self._changed.wait_for(lambda: not self._starter or session.closed or session.cancelled)
                    session.check()
                    if self.stopped:
                        raise RuntimeError(f"the {self.name} session is closed")
                    if self._usable(session):
                        process = self.process
                        self._open.add(session)
                        self._schemas.add(session.schema)
                        break
                    self._starter = session
                self._end()
                self._start(session)
            finally:
                if self._starter is session:   # also after a Ctrl-C between two steps: stop() waits for this
                    with self._changed:
                        self._starter = None
                        self._changed.notify_all()
        if session.process is not process:
            result(session.send(process, "open", session.key, schema=session.schema))
            session.process = process
        return process

    def cancel(self, session: ProcessSession) -> None:
        with self._changed:
            self._changed.notify_all()
            process, key = self.process, None if self._starter is session else session.key
        if process:
            process.cancel(key)

    def close(self, session: ProcessSession) -> None:
        """The process stays, with what it warmed up, unless the session left something behind."""
        with self._changed:
            if session not in self._open:
                return
            process = self.process
        clean = True
        if session.known_to is process:
            try:
                answer = process.send("close", session.key)
                try:
                    clean = result(answer, CANCEL_GRACE_S)["clean"]
                except TimeoutError:
                    process.kill(f"a session did not close within {CANCEL_GRACE_S} s", session.key)
                    clean = result(answer)["clean"]
            except RuntimeError:   # the process ended, or something is left
                clean = False
        with self._changed:
            if process is self.process:
                self._open.discard(session)
                self._left_behind |= not clean

    def session(self, schema: str | None, session_properties: dict[str, Any], user: str | None = None) -> ProcessSession:
        if self.stopped:
            raise RuntimeError(f"{self.name} was stopped")
        if session_properties or user:
            raise ValueError(f"{self.name} has no session properties and no users; its settings go under `config`")
        return self.session_class(self, next(self._keys), schema)

    def stop(self) -> None:
        self.stopped = True   # before looking for the process: _start() looks after it made one
        while True:
            if process := self.process:
                process.stop()
            with self._changed:
                if self._changed.wait_for(lambda: not self._starter, 0.1):
                    break
        self._end()
