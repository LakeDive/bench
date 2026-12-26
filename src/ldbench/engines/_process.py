"""What engines that are a Python library share: the package, installed per version, and the process that runs it.

An engine that is a library shares its memory and its crashes with whoever loads it. So it runs in a child process
(_worker.py and the engine's own worker.py) that gets the CPUs and the memory of `resources`, and the times are measured
there. All sessions of a configuration are in one process. When it ends (too much memory, a crash), the statements that
run at that moment fail, and the next statement starts a new one.

On a command cluster that process is on a server of its own (_remote.py). Everything here works the same there, except
where the rows go and where the time is measured.
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import decimal
import hashlib
import itertools
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pyarrow as pa
import requests
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from .. import stack
from ..util import OfflineError, home, is_offline, log, read_json, sha256_file, write_json
from . import _child
from .base import ResolvedTarget, StatementResult, build_hashes

try:
    import fcntl
except ImportError:
    fcntl = None

PYPI = "https://pypi.org"
SPILL_SHARE = 10           # default limit of the spill files: this many times the memory ...
DISK_SHARE = 0.9           # ... or this share of the free disk, whichever is less
CANCEL_GRACE_S = 20        # a cancelled statement that still runs after this ends with its process
SIZE = re.compile(r"\d+(\.\d+)?\s?([KMGT]i?B|B)", re.IGNORECASE)
RELEASE = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")

_install_lock = threading.Lock()
_cache_lock = threading.Lock()


# ---------------------------------------------------------------- packages
def packages_dir() -> Path:
    """Shared cache of downloaded wheels and engine extensions under $LDBENCH_HOME."""
    return home() / "cache" / "packages"


def fetch(url: str, timeout: float) -> requests.Response:
    """GET, up to three times when the connection breaks. An answer that is an error is not asked for again."""
    if is_offline():
        raise OfflineError(f"offline mode forbids downloading {url}")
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
    if is_offline():
        raise OfflineError(f"offline mode requires an exact {package} version instead of 'latest'")
    return _pypi(package)["info"]["version"]


def _wheel(package: str, version: str) -> dict:
    """PyPI's entry of the wheel for this Python and machine."""
    wheels = {tag: f for f in _pypi(f"{package}/{version}")["urls"] if f["packagetype"] == "bdist_wheel"
              for tag in parse_wheel_filename(f["filename"])[3]}
    found = next((wheels[tag] for tag in sys_tags() if tag in wheels), None)
    if not found:
        raise ValueError(f"PyPI has no wheel of {package} {version} for this Python and machine")
    return found


def find_wheel(directory: Path, package: str, version: str) -> Path | None:
    """Best-matching wheel for `package==version` in `directory` for this Python and machine, or None."""
    if not directory.is_dir():
        return None
    want_name = canonicalize_name(package)
    want_ver = Version(version)
    wheels: dict[Any, Path] = {}
    for path in sorted(directory.glob("*.whl")):
        try:
            dist, ver, _, tags = parse_wheel_filename(path.name)
        except ValueError as e:
            log.debug("ignoring %s: %s", path.name, e)
            continue
        if dist == want_name and ver == want_ver:
            for tag in tags:
                wheels.setdefault(tag, path)
    return next((wheels[tag] for tag in sys_tags() if tag in wheels), None)


@contextmanager
def _package_cache_lock(cache_dir: Path, *, create: bool = True):
    """Process- and thread-safe advisory lock around the shared package cache and hashes.json."""
    with _cache_lock:
        if fcntl is None or (not create and not cache_dir.is_dir()):
            yield
            return
        cache_dir.mkdir(parents=True, exist_ok=True)
        lock_path = cache_dir / ".hashes.lock"
        with open(lock_path, "a+") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)


def _cache_hashes(cache_dir: Path) -> dict[str, str]:
    p = cache_dir / "hashes.json"
    if p.is_symlink() or not p.is_file():
        return {}
    return read_json(p)


def _record_cache_hash(cache_dir: Path, name: str, sha256: str) -> None:
    hashes = _cache_hashes(cache_dir)
    if hashes.get(name) != sha256:
        hashes[name] = sha256
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest = cache_dir / "hashes.json"
        tmp = cache_dir / f".hashes.json.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            tmp.write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")
            tmp.replace(dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def _store_bytes(cache_dir: Path, name: str, data: bytes, sha256: str) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / name
    if dest.is_symlink():
        raise ValueError(f"cached file {dest} is a symlink")
    tmp = cache_dir / f".{name}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        tmp.write_bytes(data)
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _record_cache_hash(cache_dir, name, sha256)
    return dest


def cache_file(name: str, data: bytes, sha256: str | None = None) -> Path:
    """Store `data` in the shared package cache under `name` and record its SHA-256."""
    digest = sha256 or hashlib.sha256(data).hexdigest()
    cache_dir = packages_dir()
    with _package_cache_lock(cache_dir):
        return _store_bytes(cache_dir, name, data, digest)


def cached_file(name: str) -> tuple[Path, str] | None:
    """Return `(path, sha256)` if `name` is in the shared package cache with a valid recorded hash, else None.
    Raises ValueError if the cached file was modified or is a symlink."""
    cache_dir = packages_dir()
    with _package_cache_lock(cache_dir, create=False):
        path = cache_dir / name
        if path.is_symlink():
            raise ValueError(f"cached file {path} is a symlink")
        if not path.is_file():
            return None
        hashes = _cache_hashes(cache_dir)
        expected = hashes.get(name)
        if not expected:
            return None
        actual = sha256_file(path)
        if actual != expected:
            raise ValueError(f"cached file {path} has changed (expected sha256 {expected[:12]}, got {actual[:12]})")
        return path, actual


def check_hash(name: str, sha256: str, recorded: dict[str, str] | None) -> None:
    """Before a file is used. `recorded`: build_hashes() of the measured build, None for any build."""
    if recorded is not None and recorded.get(name) != sha256:
        raise ValueError(f"{name} is not the file that was measured" if name in recorded else
                         f"the result does not have the hash of {name}")


def ensure_wheel(package: str, version: str, recorded: dict[str, str] | None = None,
                 from_dir: Path | None = None) -> tuple[Path, str]:
    """Return `(wheel_path, sha256)` from `from_dir`, the shared package cache, or PyPI (storing it in the shared
    cache so other engines reuse it without downloading again)."""
    cache_dir = packages_dir()
    with _package_cache_lock(cache_dir):
        if from_dir is not None:
            found = find_wheel(from_dir, package, version)
            if not found:
                raise ValueError(f"missing wheel for {package}=={version} in {from_dir}")
            if found.is_symlink():
                raise ValueError(f"wheel {found} is a symlink")
            data = found.read_bytes()
            sha256 = hashlib.sha256(data).hexdigest()
            check_hash(found.name, sha256, recorded)
            dest = cache_dir / found.name
            if dest.is_symlink():
                raise ValueError(f"cached file {dest} is a symlink")
            if not (dest.is_file() and sha256_file(dest) == sha256):
                _store_bytes(cache_dir, found.name, data, sha256)
            else:
                _record_cache_hash(cache_dir, found.name, sha256)
            return dest, sha256

        cached = find_wheel(cache_dir, package, version)
        if cached is not None:
            if cached.is_symlink():
                raise ValueError(f"cached file {cached} is a symlink")
            hashes = _cache_hashes(cache_dir)
            if cached.name in hashes:
                actual = sha256_file(cached)
                if actual != hashes[cached.name]:
                    raise ValueError(f"cached file {cached} has changed "
                                     f"(expected sha256 {hashes[cached.name][:12]}, got {actual[:12]})")
                check_hash(cached.name, actual, recorded)
                return cached, actual

        if is_offline():
            raise OfflineError(f"package {package}=={version} is not cached in {cache_dir}; "
                               "run `ldbench prepare` first")

        wheel = _wheel(package, version)
        r = fetch(wheel["url"], timeout=300)
        sha256 = hashlib.sha256(r.content).hexdigest()
        if sha256 != wheel["digests"]["sha256"]:
            raise ValueError(f"{wheel['filename']} is not the file that PyPI announces")
        check_hash(wheel["filename"], sha256, recorded)
        dest = _store_bytes(cache_dir, wheel["filename"], r.content, sha256)
        return dest, sha256


def wheel_info(package: str, version: str, from_dir: Path | None = None) -> dict[str, Any]:
    """Metadata of the wheel needed for `package==version` (name, version, filename, size, source) without downloading."""
    if from_dir is not None:
        found = find_wheel(from_dir, package, version)
        if found:
            return {"name": package, "version": version, "filename": found.name,
                    "size": found.stat().st_size, "source": str(found)}
        return {"name": package, "version": version, "filename": None,
                "size": None, "source": f"missing in {from_dir}"}
    if is_offline():
        cached = find_wheel(packages_dir(), package, version)
        if cached:
            return {"name": package, "version": version, "filename": cached.name,
                    "size": cached.stat().st_size, "source": str(cached)}
        return {"name": package, "version": version, "filename": None,
                "size": None, "source": "missing (offline)"}
    wheel = _wheel(package, version)
    return {"name": package, "version": version, "filename": wheel["filename"],
            "size": wheel.get("size"), "source": wheel["url"]}


def install_wheels(site: Path, packages: dict[str, str],
                   recorded: dict[str, str] | None = None,
                   from_dir: Path | None = None) -> dict[str, str]:
    """Installs exactly these versions into `site`: wheels from `from_dir`, the shared package cache, or PyPI,
    whatever index the environment configures, and nothing they depend on. Returns {file name: SHA-256}."""
    hashes: dict[str, str] = {}
    paths: list[Path] = []
    for package, version in packages.items():
        path, sha256 = ensure_wheel(package, version, recorded, from_dir=from_dir)
        hashes[path.name] = sha256
        paths.append(path)
    p = subprocess.run(["uv", "pip", "install", "--no-config", "--no-index", "--no-deps", "--python", sys.executable,
                        "--target", str(site), *(str(path) for path in paths)],
                       check=False, capture_output=True, text=True)
    if p.returncode:
        raise ValueError(f"cannot install {', '.join(hashes)}: {p.stderr.strip()[-1000:]}")
    return hashes


def _record_hashes(site: Path) -> dict[str, str]:
    if not site.is_dir() or site.is_symlink():
        return {}
    return {str(p.relative_to(site)): sha256_file(p) for p in sorted(site.glob("*.dist-info/RECORD"))}


def _verify_site_records(site: Path, expected_records: dict[str, str] | None = None, *,
                         required: bool = False) -> None:
    strict = bool(expected_records) or required
    if site.is_symlink():
        if strict:
            raise ValueError(f"site directory {site} is a symlink")
        return
    if not site.is_dir():
        if strict:
            raise ValueError(f"missing site directory {site}")
        return
    site_resolved = site.resolve()
    if expected_records:
        for rel, expected in expected_records.items():
            rec = site / rel
            if rec.is_symlink():
                raise ValueError(f"file {rec} is a symlink")
            if not rec.is_file():
                raise ValueError(f"missing file {rec}")
            if not rec.resolve().is_relative_to(site_resolved):
                raise ValueError(f"file {rec} escapes {site}")
            actual = sha256_file(rec)
            if actual != expected:
                raise ValueError(f"file {rec} has changed (expected sha256 {expected[:12]}, got {actual[:12]})")
    for rec in sorted(site.glob("*.dist-info/RECORD")):
        if rec.is_symlink():
            raise ValueError(f"file {rec} is a symlink")
        if not rec.resolve().is_relative_to(site_resolved):
            raise ValueError(f"file {rec} escapes {site}")
        with open(rec, newline="", encoding="utf-8") as f:
            for row in csv.reader(f):
                if not row or len(row) < 2 or not row[1].startswith("sha256="):
                    continue
                relpath, hash_spec = row[0], row[1]
                file_path = site / relpath
                if file_path.is_symlink():
                    raise ValueError(f"file {file_path} is a symlink")
                if not file_path.is_file():
                    raise ValueError(f"missing file {file_path}")
                if not file_path.resolve().is_relative_to(site_resolved):
                    raise ValueError(f"file {file_path} escapes {site}")
                with open(file_path, "rb") as fh:
                    digest = hashlib.file_digest(fh, "sha256").digest()
                actual_b64 = base64.urlsafe_b64encode(digest).decode().rstrip("=")
                if actual_b64 != hash_spec[len("sha256="):]:
                    raise ValueError(f"file {file_path} has changed (hash mismatch)")


def verify_build(target: Path, recorded: dict[str, str] | None = None) -> dict:
    """Verify an installed build directory: build.json, recorded hashes, extensions, installed site files, and any
    matching cached wheels. Raises ValueError or OfflineError naming any missing or changed file."""
    meta = target / "build.json"
    if meta.is_symlink():
        raise ValueError(f"file {meta} is a symlink")
    if not meta.is_file():
        err = f"{target.parent.name} {target.name} is not prepared (missing {meta}); run `ldbench prepare` first"
        raise OfflineError(err) if is_offline() else ValueError(err)
    build = read_json(meta)
    if recorded is not None and build_hashes(build) != recorded:
        raise ValueError(f"{target.parent.name} {target.name} on this machine is not the build that was "
                         "measured")
    for ext_name, ext_info in (build.get("extensions") or {}).items():
        ext_file = target / f"{ext_name}.duckdb_extension"
        if ext_file.is_symlink():
            raise ValueError(f"file {ext_file} is a symlink")
        if not ext_file.is_file():
            raise ValueError(f"missing file {ext_file}")
        expected = ext_info.get("sha256")
        if expected:
            actual = sha256_file(ext_file)
            if actual != expected:
                raise ValueError(f"file {ext_file} has changed (expected sha256 {expected[:12]}, got {actual[:12]})")
    _verify_site_records(target / "site", build.get("record_hashes"),
                         required=is_offline() and bool(build.get("wheels")))
    cache_dir = packages_dir()
    for wheel_name, expected in (build.get("wheels") or {}).items():
        cached = cache_dir / wheel_name
        if cached.is_symlink():
            raise ValueError(f"cached file {cached} is a symlink")
        if cached.is_file():
            actual = sha256_file(cached)
            if actual != expected:
                raise ValueError(f"cached file {cached} has changed "
                                 f"(expected sha256 {expected[:12]}, got {actual[:12]})")
    return build


def install_build(target: Path, fill: Callable[[Path], dict], recorded: dict[str, str] | None = None, *,
                  allow_offline_build: bool = False) -> dict:
    """The build in the directory `target`: its build.json, which says what was installed from where, with hashes. When
    there is none, `fill` installs it into another directory and returns what build.json says. A build without
    exactly the `recorded` hashes is refused."""
    with _install_lock:
        if not (target / "build.json").exists():
            if is_offline() and not allow_offline_build:
                raise OfflineError(f"{target.parent.name} {target.name} is not prepared "
                                   f"(missing {target / 'build.json'}); run `ldbench prepare` first")
            log.info("installing %s %s", target.parent.name, target.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix="install-", dir=target.parent))
            try:
                info = fill(tmp)
                rec_hashes = _record_hashes(tmp / "site")
                if rec_hashes:
                    info = {**info, "record_hashes": rec_hashes}
                write_json(tmp / "build.json", info)
                try:
                    tmp.rename(target)
                except OSError:   # another ldbench installed it meanwhile
                    if not (target / "build.json").exists():
                        raise
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return verify_build(target, recorded)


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
    """Refuses what no engine that is a library has."""
    cluster = cluster or {}
    if cluster.get("type", "docker") not in ("docker", "process", "command"):
        raise ValueError(f"{engine} runs as a single node on this machine or on a command cluster, not on a cluster of "
                         f"the type {cluster['type']}")
    if int(cluster.get("workers") or 0):
        raise ValueError(f"{engine} runs on this machine as a single node, or on one server of a command cluster: it "
                         "cannot share a query between servers, so `workers` must be 0")
    if access_control or set(catalogs) != {"iceberg"}:
        raise ValueError(f"{engine} has no access control and only the iceberg catalog")
    wrong = sorted(k for k, v in overrides.items() if v and k != "config")
    if wrong:
        raise ValueError(f"{engine} has no {', '.join(wrong)} settings; its settings go under `config`")
    if not hasattr(os, "sched_setaffinity"):
        raise ValueError(f"{engine} needs Linux here, for the limits of its process")


def storage(engine: str, cluster: dict | None = None) -> dict[str, Any]:
    """The catalog and the storage as this machine reaches them, or the server of a command `cluster`, with the engines'
    keys. The stack is read now: a Kubernetes cluster section chooses it during the run. A server without keys gets those
    of its role itself (_service.py). While `stack.s3_through()` is active, S3 traffic goes through the storage proxy."""
    s, remote = stack.STACK, (cluster or {}).get("type") == "command"
    s3 = stack.engine_s3_config(host=not remote)
    if not s3["access_key"] and not remote:
        raise ValueError(f"{engine} cannot use the AWS credential chain here: give engines a key pair of their own "
                         "(LDBENCH_S3_ENGINE_ACCESS_KEY, LDBENCH_S3_ENGINE_SECRET_KEY)")
    return {"uri": s.catalog_uri_internal if remote else s.catalog_uri_host,
            "s3_endpoint": s3["endpoint"],
            "access_key": s3["access_key"], "secret_key": s3["secret_key"],
            "region": s.region, "path_style": s3["path_style"]}


# ---------------------------------------------------------------- limits
def memory_bytes(size: Any) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([bkmgt]?)b?", str(size).strip().lower())
    value = int(float(m[1]) * 1024 ** "bkmgt".index(m[2] or "b")) if m else 0
    if not value:
        raise ValueError(f"resources.memory must be a size such as 4g, not {size!r}")
    return value


def cpu_ids(count: Any, engine: str, server: list[int] | None = None) -> list[int]:
    """`server`: the CPUs of another machine."""
    available = sorted(os.sched_getaffinity(0)) if server is None else server
    n = float(count)
    if not n.is_integer() or not 1 <= n <= len(available):
        raise ValueError(f"{engine} runs on whole CPUs of {'this machine' if server is None else 'its server'}, 1 to "
                         f"{len(available)}, not {count}")
    return available[-int(n):]


def machine_memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def spill_limit(memory: int | None) -> int:
    return _spill_limit(memory or machine_memory(), shutil.disk_usage(home()).free)


def _spill_limit(memory: int, free_disk: int) -> int:
    return min(SPILL_SHARE * memory, int(free_disk * DISK_SHARE))


class Here:
    """The place of an engine that runs on this machine. An engine asks it for the limits; the other one is
    _remote.Server."""

    server = None

    def cpu_ids(self, count: Any, engine: str) -> list[int]:
        return cpu_ids(count, engine)

    def machine_memory(self) -> int:
        return machine_memory()

    def spill_limit(self, memory: int | None) -> int:
        return spill_limit(memory)


@contextmanager
def place(engine: str, name: str, target: ResolvedTarget, worker: Path, build: Path, workdir: Path,
          cluster: dict | None, resources: dict, label: str):
    """Where the engine runs: Here, or on the server that the scripts of a command cluster deploy now. When the engine
    does not start there, the deployment is not used again."""
    if (cluster or {}).get("type") != "command":
        yield Here()
        return
    from ._remote import Server

    server = Server(engine, name, target, worker, build, workdir, cluster, resources, label)
    try:
        server.prepare()
        yield server
    except BaseException:
        server.close()
        raise


# ---------------------------------------------------------------- the process
class ProcessEnded(RuntimeError):
    """The process ended before it answered. `error_kind` as in base.ERROR_KINDS."""

    error_kind: str | None = None


class Answer(Future):
    """The answer to come. `rows`: the lines that come before it, from another machine; None after the last one."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: queue.SimpleQueue = queue.SimpleQueue()
        self.add_done_callback(lambda _: self.rows.put(None))


class Process:
    """The engine `name` in a process of its own: `worker` with the packages of `site`. Any thread may ask; the
    answers to several come in any order."""

    def __init__(self, name: str, worker: Path, site: Path, workdir: Path, memory: int | None = None,
                 spill_lock: int | None = None, on_end: Callable[[Process, str], None] = lambda process, why: None):
        """`on_end` is told why the process ended, before the statements that it ended fail; not after stop()."""
        with open(workdir / f"{name.lower()}.log", "ab") as err:
            self.proc = _child.start(site, worker, workdir, err, spill_lock)
        self._begin(name, self.proc.stdin, self.proc.stdout, on_end)
        if memory:
            threading.Thread(target=_child.watch_memory, args=(self.proc, memory, self.kill), daemon=True).start()

    def _begin(self, name: str, requests, answers, on_end: Callable[[Process, str], None]) -> None:
        """`requests`, `answers`: files to and from the worker."""
        self.name, self.on_end = name, on_end
        self._requests, self._answers = requests, answers
        self.ended = False
        self._ids = itertools.count(1)
        self._waiting: dict[int, tuple[Answer, int | None]] = {}   # request -> (its answer, its session)
        self._cancelled: set[int] = set()
        self._lock = threading.Lock()        # of the four above
        self._send_lock = threading.Lock()
        self._why: str | None = None
        self._fault: int | None = None
        self._stopped = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _end(self) -> str:
        """Ends the process, if it still runs; how it ended."""
        self.proc.kill()
        return _child.exit_text(self.proc.wait())

    def _read(self) -> None:
        try:
            self._read_answers()
        except OSError:   # the connection to another machine
            pass
        except Exception as e:  # noqa: BLE001 - else those who wait would wait for ever
            self._why = self._why or f"its answers cannot be read ({type(e).__name__})"
        how = self._end()
        text = f"the {self.name} process ended: {self._why or how}"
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

    def _read_answers(self) -> None:
        for line in self._answers:
            if not line.endswith(b"\n"):
                break
            answer = json.loads(line)
            if "ended" in answer:   # the last line of _service.py
                self._why = self._why or answer["ended"]
                break
            if why := answer.get("end"):   # the worker cannot go on, and all who wait hear it below
                self.kill(why, self._waiting[answer["id"]][1])
                continue
            if "ok" not in answer:
                self._read_rows(answer, len(line))
                continue
            with self._lock:
                future, _ = self._waiting.pop(answer.pop("id"))
            future.set_result(answer)

    def _read_rows(self, part: dict, size: int) -> None:
        """_worker.Rows.put: rows that come before the answer."""
        if n := part.get("bytes"):
            part["data"] = self._answers.read(n)
        part["size"] = size + len(part.get("data", b""))
        with self._lock:
            answer, _ = self._waiting.get(part["id"], (None, None))
        if answer and part["size"] == size + (n or 0):   # else the process ended in the middle
            answer.rows.put(part)

    def has_read(self, session: int, part: dict) -> None:
        self._write({"op": "read", "id": part["id"], "session": session, "bytes": part["size"]})

    def _write(self, message: dict) -> None:
        try:
            with self._send_lock:
                self._requests.write(json.dumps(message).encode() + b"\n")
                self._requests.flush()
        except (OSError, ValueError):   # it ended, and _read() tells those who wait
            pass

    def send(self, op: str, session: int | None = None, **message) -> Answer:
        """The answer to come, for result()."""
        future = Answer()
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
        self._kill()

    def _kill(self) -> None:
        self.proc.kill()

    def stop(self) -> None:
        self._stopped = True
        self.kill("it was stopped")   # nothing to save: the tables are read-only and the rest is in memory
        self._reader.join()
        for pipe in (self._requests, self._answers):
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

    def send(self, process: Process, op: str, key: int | None, **message) -> Answer:
        """Nothing is sent after a cancel or a close, and they see what was sent before."""
        with self._lock:
            self.check()
            if op == "open":
                self.known_to = process
            return process.send(op, key, **message)

    @contextmanager
    def _statement(self):
        with self._lock:
            self._busy, self.cancelled = True, False
        try:
            yield
        finally:
            with self._lock:
                self._busy = False

    def _ask(self, op: str, **message) -> dict:
        with self._statement():
            return result(self.send(self.running.ready(self), op, self.key, **message))

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        """`wall_ms` is measured in the engine's process, from the call until all rows are Python values, or with
        `fetch=False` are counted; the way of the rows from there to the harness is not part of it. From a server of
        its own it is: see _execute_there()."""
        if self.running.place.server:
            return self._execute_there(sql, fetch)
        r = self._ask("execute", sql=sql, fetch=fetch)
        rows = [tuple(map(_decode, row)) for row in r["rows"] or []] if fetch else None
        return StatementResult(rows, r["columns"], None, r["wall_ms"], r["stats"], r["row_count"])

    def _execute_there(self, sql: str, fetch: bool) -> StatementResult:
        """`wall_ms` is measured here, from waiting for the process until the last row is read (before stats
        collection), as for an engine that is a server. So the rows come here also with `fetch=False`: DuckDB
        1.5 and DataFusion send counted rows as Arrow batches, while DuckDB 2.x sends the first 2,000 rows as
        JSON (to keep its profiling statistics) and streams any further rows as Arrow."""
        rows, count, wall_ms = [] if fetch else None, 0, None
        with self._statement():
            started = time.perf_counter()
            process = self.running.ready(self)
            answer = self.send(process, "execute", self.key, sql=sql, fetch=fetch, stream=True)
            try:
                while (part := answer.rows.get()) is not None:
                    if "arrow" in part:
                        count += sum(batch.num_rows for batch in pa.ipc.open_stream(part["data"]))
                    elif "rows" in part:
                        count += len(part["rows"])
                        if fetch:
                            rows += [tuple(map(_decode, row)) for row in part["rows"]]
                    else:
                        wall_ms = (time.perf_counter() - started) * 1000
                    process.has_read(self.key, part)
            except BaseException:   # nobody reads the rest
                process.cancel(self.key)
                raise
            r = result(answer)
        return StatementResult(rows, r["columns"], None, wall_ms, r["stats"], count)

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
                 resources: dict, memory: int | None, place: Here | None = None):
        """`request`: what the worker's start() gets, also after a restart."""
        self.place = place or Here()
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
                **(self.place.server.describe() if self.place.server else {}),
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
        message = dict(self.request)
        if server := self.place.server:
            self.process = server.process(self._ended)
            message = server.message(message, self.memory)
        else:
            self.spill, lock = _child.new_spill_directory(home() / self.name.lower())
            message["temp_directory"] = str(self.spill)
            try:
                self.process = Process(self.name, self.worker, self.site, self.workdir, self.memory, lock, self._ended)
            finally:
                os.close(lock)   # the process has its own copy
        try:
            if self.stopped:
                raise RuntimeError(f"{self.name} was stopped")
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
        if session_properties:
            raise ValueError(f"{self.name} has no session properties; its settings go under `config`")
        # Library engines have no per-user accounts; each virtual user still gets its own isolated session.
        return self.session_class(self, next(self._keys), schema)

    def cpu_targets(self) -> list[dict[str, Any]]:
        """Declare this engine's process (or remote server) for external cgroup v2 CPU measurement."""
        if self.place.server:
            return [{"name": self.name.lower(), "role": "engine", "service": self.place.server}]
        return [{"name": self.name.lower(), "role": "engine",
                 "pid": lambda: self.process.proc.pid if self.process and not self.process.ended else None}]

    def stop(self) -> None:
        self.stopped = True   # before looking for the process: _start() looks after it made one
        while True:
            if process := self.process:
                process.stop()
            with self._changed:
                if self._changed.wait_for(lambda: not self._starter, 0.1):
                    break
        self._end()
        if self.place.server:
            self.place.server.release()
