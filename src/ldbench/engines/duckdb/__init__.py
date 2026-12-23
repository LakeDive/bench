"""DuckDB: a single-node engine that runs in a process of its own, next to the harness.

A target is an exact DuckDB release ("2.0.1"; "latest" becomes one). Its Python package (PyPI) and the extensions that
read Iceberg tables (extensions.duckdb.org, signed by the DuckDB team) are installed once per version below
$LDBENCH_HOME/duckdb, so several versions run side by side and none touches ldbench's own environment.

DuckDB is a library: whoever loads it shares its memory and its crashes. worker.py therefore loads it in a child
process that gets the CPUs and the memory of `resources`, and measures there. A query that ends that process (too much
memory, a crash) fails alone; the next statement starts a new one.
"""

from __future__ import annotations

import datetime as dt
import decimal
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import requests

from ... import stack
from ...util import home, log, read_json, write_json
from ..base import ResolvedTarget, StatementResult

PYPI = "https://pypi.org"
EXTENSION_REPOSITORY = "https://extensions.duckdb.org"
EXTENSIONS = ("httpfs", "avro", "iceberg")   # iceberg needs the other two
# Older releases return wrong rows without an error for tables ldbench writes: a date range on tables partitioned by
# month (1.4.4) or by a date column (1.4.5, 1.5.0), a filter on two columns of tables with several files (1.5.0-1.5.3).
MIN_VERSION = (1, 5, 4)
PYTZ = "pytz==2025.2"   # DuckDB 1.x needs it to return TIMESTAMP WITH TIME ZONE

_SIZE = re.compile(r"\d+(\.\d+)?\s?([KMGT]i?B|B)", re.IGNORECASE)
_NAMES = re.compile(r"[a-z_]+(,[a-z_]+)*")
# The settings a run config may change, with the values they take. Everything else is refused: DuckDB settings can
# also read local files, load extensions or send data elsewhere.
SETTINGS: dict[str, Any] = {
    "async_threads": int, "disable_parquet_prefetching": bool, "disabled_optimizers": _NAMES,
    "dynamic_or_filter_threshold": int, "enable_external_file_cache": bool, "enable_http_metadata_cache": bool,
    "external_file_cache_spill": bool, "iceberg_enable_manifest_cache": bool, "late_materialization_max_rows": int,
    "max_temp_directory_size": _SIZE, "memory_limit": _SIZE, "merge_join_threshold": int,
    "nested_loop_join_threshold": int, "parquet_metadata_cache": bool, "perfect_ht_threshold": int,
    "prefetch_all_parquet_files": bool, "preserve_insertion_order": bool, "read_ahead_depth": int, "threads": int,
}
MEMORY_SHARE = 0.8         # DuckDB's own default: 80% of the memory it sees; the rest is for what it does not count
MEMORY_CHECK_S = 0.01
SPILL_SHARE = 10           # default max_temp_directory_size: this many times the memory ...
DISK_SHARE = 0.9           # ... or this share of the free disk (DuckDB's own default), whichever is less
CANCEL_GRACE_S = 20        # a cancelled statement that still runs after this ends with its process
WORKER = Path(__file__).with_name("worker.py")

_install_lock = threading.Lock()


# ---------------------------------------------------------------- targets
def _latest() -> str:
    r = requests.get(f"{PYPI}/pypi/duckdb/json", timeout=60)
    r.raise_for_status()
    return r.json()["info"]["version"]


def _checked_version(spec: str) -> str:
    if not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", spec):
        raise ValueError(f"a DuckDB target is an exact release such as 2.0.1, or latest, not {spec!r}")
    if tuple(map(int, spec.split("."))) < MIN_VERSION:
        raise ValueError(f"DuckDB {spec} returns wrong rows for some Iceberg tables without an error (filters on "
                         f"partitioned tables or several files); use {'.'.join(map(str, MIN_VERSION))} or newer")
    return spec


def _build_dir(version: str) -> Path:
    # the package is compiled for one Python version
    return home() / "duckdb" / f"{version}-{sys.implementation.cache_tag}"


def _pip_install(site: Path, *packages: str) -> None:
    """From PyPI only: no configuration file, other index or source build."""
    env = {k: v for k, v in os.environ.items() if not re.match(r"UV_(.*INDEX.*|FIND_LINKS)$", k)}
    p = subprocess.run(["uv", "pip", "install", "--no-config", "--default-index", f"{PYPI}/simple", "--no-deps",
                        "--only-binary", ":all:", "--python", sys.executable, "--target", str(site), *packages],
                       check=False, env=env, capture_output=True, text=True)
    if p.returncode:
        raise ValueError(f"cannot install {', '.join(packages)}: {p.stderr.strip()[-1000:]}")


def _install(version: str) -> dict:
    """The installed build: build.json, what was installed from where, with hashes. An extension can be published again
    under the same address, so what is recorded is what this directory holds."""
    target = _build_dir(version)
    with _install_lock:
        if (target / "build.json").exists():
            return read_json(target / "build.json")
        log.info("installing DuckDB %s", version)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix="install-", dir=target.parent))
        try:
            _pip_install(tmp / "site", f"duckdb=={version}", *([PYTZ] if version.startswith("1.") else []))
            probe = _ask_once(tmp, [])
            if probe["version"] != version:
                raise RuntimeError(f"the package duckdb {version} contains DuckDB {probe['version']}")
            extensions = {}
            for name in EXTENSIONS:
                url = f"{EXTENSION_REPOSITORY}/v{version}/{probe['platform']}/{name}.duckdb_extension.gz"
                r = requests.get(url, timeout=300)
                r.raise_for_status()
                data = gzip.decompress(r.content)
                (tmp / f"{name}.duckdb_extension").write_bytes(data)
                extensions[name] = {"url": url, "sha256": hashlib.sha256(data).hexdigest()}
            for name, commit in _ask_once(tmp, _extension_files(tmp))["extensions"].items():
                extensions[name]["commit"] = commit
            build = {"kind": "pypi", "package": f"duckdb=={version}", "commit": probe["commit"],
                     "python": sys.implementation.cache_tag, "platform": probe["platform"], "extensions": extensions}
            write_json(tmp / "build.json", build)
            try:
                tmp.rename(target)
            except OSError:   # another ldbench installed it meanwhile
                if not (target / "build.json").exists():
                    raise
            return read_json(target / "build.json")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _extension_files(build: Path) -> list[str]:
    return [str(build / f"{name}.duckdb_extension") for name in EXTENSIONS]


def _ask_once(build: Path, extensions: list[str]) -> dict:
    with tempfile.TemporaryDirectory(dir=build) as d:
        p = _Process(build, Path(d), None)
        try:
            return p.ask("start", extensions=extensions, temp_directory=d)
        finally:
            p.stop()


# ---------------------------------------------------------------- the process
class ProcessEnded(RuntimeError):
    """The DuckDB process ended while it was needed."""


class _Process:
    """worker.py with one DuckDB build. One thread asks at a time, except for cancel()."""

    def __init__(self, build: Path, workdir: Path, memory_bytes: int | None, spill_lock: int | None = None):
        # nothing of the harness's environment that DuckDB could use: no credentials, proxies or home directory
        env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TZ") if k in os.environ}
        with open(workdir / "duckdb.log", "ab") as err:
            self.proc = subprocess.Popen([sys.executable, "-I", "-S", str(WORKER), str(build / "site")],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, cwd=workdir,
                                         env={**env, "HOME": str(workdir)}, start_new_session=True,
                                         pass_fds=[] if spill_lock is None else [spill_lock])
        self._send_lock = threading.Lock()
        self._id = 0
        self._running: int | None = None
        self._cancelled: int | None = None
        self.end_reason: str | None = None
        if memory_bytes:
            threading.Thread(target=self._watch_memory, args=(memory_bytes,), daemon=True).start()

    def _watch_memory(self, limit: int) -> None:
        """The memory limit of the process, like that of a container: what it really uses, without the pages of files
        that the system can drop. (RLIMIT_DATA and RLIMIT_AS count reserved memory, which is about twice as much.)"""
        while self.proc.poll() is None:
            used = _memory_in_use(self.proc.pid)
            if used > limit:
                self.kill(f"it used {used / 2**20:.0f} MiB, the limit is {limit / 2**20:.0f} MiB")
                return
            time.sleep(MEMORY_CHECK_S)

    def _send(self, message: dict) -> None:
        with self._send_lock:
            self.proc.stdin.write(json.dumps(message).encode() + b"\n")
            self.proc.stdin.flush()

    def ask(self, op: str, **message) -> dict:
        self._id += 1
        self._running = self._id
        try:
            self._send({"op": op, "id": self._id, **message})
            line = self.proc.stdout.readline()
        except OSError:
            line = b""
        finally:
            self._running = None
        if not line.endswith(b"\n"):
            self.proc.kill()
            code = self.proc.wait()
            raise ProcessEnded("the DuckDB process ended: " + (
                self.end_reason or (f"signal {-code}" if code < 0 else f"exit code {code}")))
        answer = json.loads(line)
        if not answer.pop("ok"):
            raise RuntimeError(answer["error"])
        return answer

    def cancel(self) -> None:
        statement = self._running
        if statement is None or statement == self._cancelled:
            return
        self._cancelled = statement
        try:
            self._send({"op": "cancel", "id": statement})
        except OSError:
            return   # the process ended, and ask() tells

        def give_up() -> None:
            if self._running == statement:
                self.kill(f"the statement still ran {CANCEL_GRACE_S} s after it was cancelled")

        timer = threading.Timer(CANCEL_GRACE_S, give_up)
        timer.daemon = True
        timer.start()

    def kill(self, reason: str) -> None:
        self.end_reason = self.end_reason or reason
        self.proc.kill()

    def stop(self) -> None:
        self.proc.kill()   # nothing to save: the catalog is read-only and the database in memory
        self.proc.wait()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def _new_spill_directory() -> tuple[Path, int]:
    """A directory for the temporary files of one DuckDB process and a file descriptor that locks it. The process
    inherits the lock, so the directory is locked for as long as the process lives, even if ldbench is gone. Those
    without a lock are left from a run that was killed, and are removed here."""
    root = home() / "duckdb"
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


def _memory_in_use(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as f:
            return 1024 * sum(int(line.split()[1]) for line in f if line.startswith(("RssAnon:", "RssShmem:")))
    except (OSError, ValueError):
        return 0   # it just ended


# ---------------------------------------------------------------- the running engine
_DECODE = {"decimal": decimal.Decimal, "date": dt.date.fromisoformat, "datetime": dt.datetime.fromisoformat,
           "time": dt.time.fromisoformat, "interval": lambda parts: dt.timedelta(*parts), "bytes": bytes.fromhex,
           "list": lambda items: [_decode(x) for x in items], "row": lambda items: tuple(map(_decode, items)),
           "map": lambda items: {_decode(k): _decode(v) for k, v in items}}


def _decode(cell: Any) -> Any:
    if isinstance(cell, dict):
        (kind, content), = cell.items()
        return _DECODE[kind](content)
    return cell


class DuckDBSession:
    def __init__(self, running: RunningDuckDB, schema: str | None):
        self.running, self.schema = running, schema

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        """`wall_ms` is measured in the DuckDB process, from the call until all rows are Python values; the way of the
        rows from there to the harness is not part of it."""
        r = self.running.ask(self, "execute", sql=sql, fetch=fetch)
        rows = [tuple(map(_decode, row)) for row in r["rows"] or []] if fetch else None
        return StatementResult(rows, r["columns"], None, r["wall_ms"], r["stats"], r["row_count"])

    def explain(self, sql: str) -> str:
        return self.running.ask(self, "explain", sql=sql)["text"]

    def cancel(self) -> None:
        process = self.running.process
        if process and self.running.current is self:
            process.cancel()

    def close(self) -> None:
        if self.running.current is self:
            self.running.current = None


class RunningDuckDB:
    def __init__(self, target: ResolvedTarget, workdir: Path, request: dict, resources: dict, memory_bytes: int | None):
        self.target = target
        self.workdir, self.request, self.memory_bytes = workdir, request, memory_bytes
        self.process: _Process | None = None
        self.spill: Path | None = None
        self.current: DuckDBSession | None = None   # the open session
        self.opened: DuckDBSession | None = None    # the session the process knows
        self.stopped = False
        info = self._start()
        self.effective_config: dict[str, Any] = {
            "settings": info["settings"], "extensions": info["extensions"], "client": "in-process",
            "resources": resources, "cluster": {"type": "process", "workers": 0, "nodes": 1},
            "restarts": [],   # why the process was started again; the caches are cold after that
        }

    def _start(self) -> dict:
        self.spill, lock = _new_spill_directory()
        try:
            self.process = _Process(_build_dir(self.target.version), self.workdir, self.memory_bytes, lock)
        finally:
            os.close(lock)   # the process has its own copy
        self.opened = None
        try:
            return self.process.ask("start", **self.request, temp_directory=str(self.spill))
        except BaseException:
            self._end()
            raise

    def _end(self) -> None:
        if self.process:
            self.process.stop()
            self.process = None
        if self.spill:
            shutil.rmtree(self.spill, ignore_errors=True)

    def ask(self, session: DuckDBSession, op: str, **message) -> dict:
        if self.stopped or session is not self.current:
            raise RuntimeError("the DuckDB session is closed")
        if self.process and self.opened not in (None, session):
            self._end()   # a process has one session: its settings are locked, and it may have left views
        if self.process is None:
            self._start()
        try:
            if self.opened is not session:
                try:
                    self.process.ask("open", schema=session.schema)
                except RuntimeError as e:
                    if not isinstance(e, ProcessEnded):   # e.g. cancelled: its settings may be locked by now
                        self._end()
                    raise
                self.opened = session
            return self.process.ask(op, **message)
        except ProcessEnded as e:
            log.warning("%s; the next statement starts a new one", e)
            self.effective_config["restarts"].append(str(e))
            self._end()
            raise

    def session(self, schema: str | None, session_properties: dict[str, Any],
                user: str | None = None) -> DuckDBSession:
        if self.stopped:
            raise RuntimeError("DuckDB was stopped")
        if session_properties or user:
            raise ValueError("DuckDB has no session properties and no users; its settings go under `config`")
        if self.current:
            raise ValueError("DuckDB runs one session at a time here: two would share the CPUs and the memory of the "
                             "configuration")
        self.current = DuckDBSession(self, schema)
        return self.current

    def stop(self) -> None:
        self.stopped = True
        self.current = None
        self._end()


# ---------------------------------------------------------------- the engine
def _bytes(size: Any) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([bkmgt]?)b?", str(size).strip().lower())
    value = int(float(m[1]) * 1024 ** "bkmgt".index(m[2] or "b")) if m else 0
    if not value:
        raise ValueError(f"resources.memory must be a size such as 4g, not {size!r}")
    return value


def _cpus(count: Any) -> list[int]:
    available = sorted(os.sched_getaffinity(0))
    n = float(count)
    if not n.is_integer() or not 1 <= n <= len(available):
        raise ValueError(f"DuckDB runs on whole CPUs of this machine, 1 to {len(available)}, not {count}")
    return available[-int(n):]


def _checked_settings(config: dict[str, Any]) -> dict[str, str]:
    out = {}
    for name, value in config.items():
        kind = SETTINGS.get(name)
        if kind is None:
            raise ValueError(f"the DuckDB setting {name!r} cannot be changed by a run config; available: "
                             f"{', '.join(sorted(SETTINGS))}")
        if kind is bool:
            ok = isinstance(value, bool)
        elif kind is int:
            ok = isinstance(value, int) and not isinstance(value, bool)
        else:
            ok = isinstance(value, str) and kind.fullmatch(value) is not None
        if not ok:
            what = {bool: "true or false", int: "a number", _SIZE: "a size such as 2GB"}.get(kind, "names, a,b")
            raise ValueError(f"the DuckDB setting {name} takes {what}, not {value!r}")
        out[name] = str(value).lower() if kind is bool else str(value)
    return out


def _storage() -> dict[str, Any]:
    """The catalog and the storage as this machine reaches them, with the engines' keys. The stack is read now: a
    Kubernetes cluster section chooses it during the run."""
    s = stack.STACK
    access, secret = ((s.access_key, s.secret_key) if s.engine_access_key is None else
                      (s.engine_access_key, s.engine_secret_key))
    if not access:
        raise ValueError("DuckDB cannot use the AWS credential chain here: give engines a key pair of their own "
                         "(LDBENCH_S3_ENGINE_ACCESS_KEY, LDBENCH_S3_ENGINE_SECRET_KEY)")
    return {"uri": s.catalog_uri_host, "s3_endpoint": s.s3_endpoint_host, "access_key": access, "secret_key": secret,
            "region": s.region, "path_style": s.path_style}


class DuckDBEngine:
    name = "duckdb"
    sql_dialect = "duckdb"
    capabilities = frozenset({"explain"})
    single_node = True

    def __init__(self) -> None:
        self._latest: str | None = None
        self._lock = threading.Lock()

    def check_stack(self) -> None:
        _storage()

    def resolve(self, spec: str) -> ResolvedTarget:
        version = str(spec).strip()
        if version == "latest":
            with self._lock:
                version = self._latest = self._latest or _latest()
        return ResolvedTarget(self.name, spec, None, version, None, _install(_checked_version(version)))

    def start(self, target: ResolvedTarget, overrides: dict[str, Any], resources: dict[str, Any], *,
              cluster: dict[str, Any] | None = None, catalogs: tuple[str, ...] = ("iceberg",), label: str = "run",
              access_control: dict[str, Any] | None = None) -> RunningDuckDB:
        cluster = cluster or {}
        if cluster.get("type", "docker") not in ("docker", "process") or int(cluster.get("workers") or 0):
            raise ValueError("DuckDB runs on this machine as a single node: no workers, no command or external cluster")
        if access_control or set(catalogs) != {"iceberg"}:
            raise ValueError("DuckDB has no access control and only the iceberg catalog")
        wrong = sorted(k for k, v in overrides.items() if v and k != "config")
        if wrong:
            raise ValueError(f"DuckDB has no {', '.join(wrong)} settings; its settings go under `config`")
        if not hasattr(os, "sched_setaffinity"):
            raise ValueError("DuckDB needs Linux here, for the limits of its process")
        settings = _checked_settings(overrides.get("config") or {})
        memory, cpus = resources.get("memory"), resources.get("cpus")
        memory_bytes = _bytes(memory) if memory else None
        machine = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        home().mkdir(parents=True, exist_ok=True)
        spill = min(SPILL_SHARE * (memory_bytes or machine), int(shutil.disk_usage(home()).free * DISK_SHARE))
        defaults: dict[str, Any] = {"max_temp_directory_size": f"{spill}B"}
        if memory_bytes:
            defaults["memory_limit"] = f"{int(memory_bytes * MEMORY_SHARE)}B"
        cpu_ids = _cpus(cpus) if cpus else None
        if cpu_ids:   # what DuckDB takes by default on a machine with that many CPUs
            defaults.update({"threads": len(cpu_ids), "async_threads": min(4 * len(cpu_ids), 256)})
        workdir = home() / "engines" / re.sub(r"[^A-Za-z0-9._-]", "_", label)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "duckdb.log").unlink(missing_ok=True)
        request = {
            "cpus": cpu_ids, "extensions": _extension_files(_build_dir(target.version)), "defaults": defaults,
            "settings": settings, "report": [*SETTINGS, "TimeZone"],
            "allowed": [stack.STACK.warehouse, stack.STACK.catalog_uri_host.rstrip("/") + "/"],
            "catalog": _storage()}
        log.info("starting DuckDB %s", target.version)
        return RunningDuckDB(target, workdir, request, {"memory": memory, "cpus": cpus}, memory_bytes)


ENGINE = DuckDBEngine()
