"""DuckDB: a single-node engine that runs in a process of its own, next to the harness.

A target is an exact DuckDB release ("2.0.1"; "latest" becomes one). Its Python package (PyPI) and the extensions that
read Iceberg tables (extensions.duckdb.org, signed by the DuckDB team) are installed once per version below
$LDBENCH_HOME/duckdb, so several versions run side by side and none touches ldbench's own environment.

It runs in a process of its own (engines/_process.py): worker.py is what happens there.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import requests

from ... import stack
from ...util import home, log, read_json, write_json
from .. import _process
from .._process import Process, RunningProcess
from ..base import ResolvedTarget

EXTENSION_REPOSITORY = "https://extensions.duckdb.org"
EXTENSIONS = ("httpfs", "avro", "iceberg")   # iceberg needs the other two
# Older releases return wrong rows without an error for tables ldbench writes: a date range on tables partitioned by
# month (1.4.4) or by a date column (1.4.5, 1.5.0), a filter on two columns of tables with several files (1.5.0-1.5.3).
MIN_VERSION = (1, 5, 4)
PYTZ = "2025.2"            # DuckDB 1.x needs it to return TIMESTAMP WITH TIME ZONE
PYARROW = "27.0.0"         # reads the rows that are only counted
LAYOUT = 2                 # of a build's directory; one more when an older build must not be used any longer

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
WORKER = Path(__file__).with_name("worker.py")

_install_lock = threading.Lock()


# ---------------------------------------------------------------- targets
def _checked_version(spec: str) -> str:
    if not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", spec):
        raise ValueError(f"a DuckDB target is an exact release such as 2.0.1, or latest, not {spec!r}")
    if tuple(map(int, spec.split("."))) < MIN_VERSION:
        raise ValueError(f"DuckDB {spec} returns wrong rows for some Iceberg tables without an error (filters on "
                         f"partitioned tables or several files); use {'.'.join(map(str, MIN_VERSION))} or newer")
    return spec


def _build_dir(version: str) -> Path:
    # the package is compiled for one Python version
    return home() / "duckdb" / f"{version}-{sys.implementation.cache_tag}-{LAYOUT}"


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
            wheels = _process.install_wheels(tmp / "site", {
                "duckdb": version, "pyarrow": PYARROW, **({"pytz": PYTZ} if version.startswith("1.") else {})})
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
                     "python": sys.implementation.cache_tag, "platform": probe["platform"],
                     "wheels": wheels, "extensions": extensions}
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
        p = Process("DuckDB", WORKER, build / "site", Path(d))
        try:
            return p.ask("start", extensions=extensions, temp_directory=d)
        finally:
            p.stop()


class RunningDuckDB(RunningProcess):
    def __init__(self, target: ResolvedTarget, workdir: Path, request: dict, resources: dict, memory: int | None):
        super().__init__(target, "DuckDB", WORKER, _build_dir(target.version) / "site", workdir, request, resources, memory)

    def describe(self, info: dict) -> dict[str, Any]:
        return {**super().describe(info), "extensions": info["extensions"]}


# ---------------------------------------------------------------- the engine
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
    capabilities = frozenset({"explain", "concurrent_sessions"})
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
                version = self._latest = self._latest or _process.latest_release("duckdb")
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
        memory_bytes = _process.memory_bytes(memory) if memory else None
        defaults: dict[str, Any] = {"max_temp_directory_size": f"{_process.spill_limit(memory_bytes)}B"}
        if memory_bytes:
            defaults["memory_limit"] = f"{int(memory_bytes * MEMORY_SHARE)}B"
        cpu_ids = _process.cpu_ids(cpus, "DuckDB") if cpus else None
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
