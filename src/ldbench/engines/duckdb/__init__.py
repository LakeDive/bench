"""DuckDB: a single-node engine that runs in a process of its own, next to the harness or on a server of its own.

A target is an exact DuckDB release ("2.0.1"; "latest" becomes one). Its Python package (PyPI) and the extensions that
read Iceberg tables (extensions.duckdb.org, signed by the DuckDB team) are installed once per version below
$LDBENCH_HOME/duckdb, so several versions run side by side and none touches ldbench's own environment.

It runs in a process of its own (engines/_process.py): worker.py is what happens there.
"""

from __future__ import annotations

import gzip
import hashlib
import platform as _platform
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from ... import stack
from ...util import home, log
from .. import _process
from .._process import SIZE, Process, RunningProcess
from ..base import ResolvedTarget

EXTENSION_REPOSITORY = "https://extensions.duckdb.org"
EXTENSIONS = ("httpfs", "avro", "iceberg")   # iceberg needs the other two
# Older releases return wrong rows without an error for tables ldbench writes: a date range on tables partitioned by
# month (1.4.4) or by a date column (1.4.5, 1.5.0), a filter on two columns of tables with several files (1.5.0-1.5.3).
MIN_VERSION = (1, 5, 4)
PYTZ = "2025.2"            # DuckDB 1.x needs it to return TIMESTAMP WITH TIME ZONE
PYARROW = "27.0.0"         # reads the rows that are only counted
LAYOUT = 2                 # of a build's directory; one more when an older build must not be used any longer

_NAMES = re.compile(r"[a-z_]+(,[a-z_]+)*")
# The settings a run config may change, with the values they take. Everything else is refused: DuckDB settings can
# also read local files, load extensions or send data elsewhere.
SETTINGS: dict[str, Any] = {
    "async_threads": int, "disable_parquet_prefetching": bool, "disabled_optimizers": _NAMES,
    "dynamic_or_filter_threshold": int, "enable_external_file_cache": bool, "enable_http_metadata_cache": bool,
    "external_file_cache_spill": bool, "iceberg_enable_manifest_cache": bool, "late_materialization_max_rows": int,
    "max_temp_directory_size": SIZE, "memory_limit": SIZE, "merge_join_threshold": int,
    "nested_loop_join_threshold": int, "parquet_metadata_cache": bool, "perfect_ht_threshold": int,
    "prefetch_all_parquet_files": bool, "preserve_insertion_order": bool, "read_ahead_depth": int, "threads": int,
}
MEMORY_SHARE = 0.8         # DuckDB's own default: 80% of the memory it sees; the rest is for what it does not count
WORKER = Path(__file__).with_name("worker.py")


# ---------------------------------------------------------------- targets
def _checked_version(spec: str) -> str:
    if not _process.RELEASE.fullmatch(spec):
        raise ValueError(f"a DuckDB target is an exact release such as 2.0.1, or latest, not {spec!r}")
    if tuple(map(int, spec.split("."))) < MIN_VERSION:
        raise ValueError(f"DuckDB {spec} returns wrong rows for some Iceberg tables without an error (filters on "
                         f"partitioned tables or several files); use {'.'.join(map(str, MIN_VERSION))} or newer")
    return spec


def _build_dir(version: str) -> Path:
    # the package is compiled for one Python version
    return home() / "duckdb" / f"{version}-{sys.implementation.cache_tag}-{LAYOUT}"


def packages_for(version: str) -> dict[str, str]:
    """Exact Python packages required to run DuckDB `version`."""
    return {"duckdb": version, "pyarrow": PYARROW, **({"pytz": PYTZ} if version.startswith("1.") else {})}


def extension_platform() -> str:
    """DuckDB's extension repository platform name for this host."""
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
        _platform.machine().lower(), _platform.machine().lower())
    if sys.platform == "darwin":
        return f"osx_{arch}"
    if sys.platform == "win32":
        return f"windows_{arch}"
    return f"linux_{arch}"


def _extension_cache_name(version: str, plat: str, name: str) -> str:
    return f"duckdb-v{version}-{plat}-{name}.duckdb_extension.gz"


def _find_extension_in_dir(from_dir: Path, version: str, plat: str, name: str) -> Path | None:
    for cand in (
        from_dir / _extension_cache_name(version, plat, name),
        from_dir / f"v{version}" / plat / f"{name}.duckdb_extension.gz",
        from_dir / f"{name}.duckdb_extension.gz",
        from_dir / f"{name}.duckdb_extension",
    ):
        if cand.is_file():
            return cand
    return None


def _install(version: str, recorded: dict[str, str] | None = None, from_dir: Path | None = None) -> dict:
    """The installed build. An extension can be published again under the same address, so what is recorded is what the
    directory holds."""
    def fill(tmp: Path) -> dict:
        pkgs = packages_for(version)
        if from_dir is not None:
            wheels = _process.install_wheels(tmp / "site", pkgs, recorded, from_dir=from_dir)
        else:
            wheels = _process.install_wheels(tmp / "site", pkgs, recorded)
        probe = _ask_once(tmp, [])
        if probe["version"] != version:
            raise RuntimeError(f"the package duckdb {version} contains DuckDB {probe['version']}")
        extensions = {}
        for name in EXTENSIONS:
            url = f"{EXTENSION_REPOSITORY}/v{version}/{probe['platform']}/{name}.duckdb_extension.gz"
            cache_name = _extension_cache_name(version, probe["platform"], name)
            if from_dir is not None:
                found = _find_extension_in_dir(from_dir, version, probe["platform"], name)
                if not found:
                    raise ValueError(f"missing DuckDB extension {name} for v{version} ({probe['platform']}) "
                                     f"in {from_dir}")
                raw = found.read_bytes()
                data = gzip.decompress(raw) if found.suffix == ".gz" else raw
                source = f"local:{found.name}"
            else:
                cached = _process.cached_file(cache_name)
                if cached is not None:
                    data = gzip.decompress(cached[0].read_bytes())
                else:
                    raw = _process.fetch(url, timeout=300).content
                    data = gzip.decompress(raw)
                    _process.cache_file(cache_name, raw)
                source = url
            extensions[name] = {"url": source, "sha256": hashlib.sha256(data).hexdigest()}
            _process.check_hash(name, extensions[name]["sha256"], recorded)
            (tmp / f"{name}.duckdb_extension").write_bytes(data)
        for name, commit in _ask_once(tmp, _extension_files(tmp))["extensions"].items():
            extensions[name]["commit"] = commit
        return {"kind": "pypi", "package": f"duckdb=={version}", "commit": probe["commit"],
                "python": sys.implementation.cache_tag, "platform": probe["platform"],
                "wheels": wheels, "extensions": extensions}

    return _process.install_build(_build_dir(version), fill, recorded, allow_offline_build=from_dir is not None)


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
    def __init__(self, target: ResolvedTarget, workdir: Path, request: dict, resources: dict, memory: int | None,
                 place: _process.Here | None = None):
        super().__init__(target, "DuckDB", WORKER, _build_dir(target.version) / "site", workdir, request, resources, memory,
                         place)

    def describe(self, info: dict) -> dict[str, Any]:
        return {**super().describe(info), "extensions": info["extensions"]}


# ---------------------------------------------------------------- the engine
class DuckDBEngine:
    name = "duckdb"
    sql_dialect = "duckdb"
    capabilities = frozenset({"explain", "concurrent_sessions", "command", "storage_proxy"})
    single_node = True
    release = _process.RELEASE

    def __init__(self) -> None:
        self._latest: str | None = None
        self._lock = threading.Lock()

    def check_stack(self, cluster: dict | None = None) -> None:
        _process.storage("DuckDB", cluster)

    def resolve(self, spec: str, recorded: dict[str, str] | None = None,
                from_dir: Path | None = None) -> ResolvedTarget:
        version = str(spec).strip()
        if version == "latest":
            with self._lock:
                version = self._latest = self._latest or _process.latest_release("duckdb")
        ver = _checked_version(version)
        build = _install(ver, recorded, from_dir=from_dir) if from_dir is not None else _install(ver, recorded)
        return ResolvedTarget(self.name, spec, None, version, None, build)

    def check_config(self, overrides: dict[str, Any]) -> dict[str, str]:
        """The settings of a target or variant as texts; ValueError when a run config must not have them."""
        _process.check_start("DuckDB", overrides)
        return _process.checked_settings("DuckDB", SETTINGS, overrides.get("config") or {})

    def start(self, target: ResolvedTarget, overrides: dict[str, Any], resources: dict[str, Any], *,
              cluster: dict[str, Any] | None = None, catalogs: tuple[str, ...] = ("iceberg",), label: str = "run",
              access_control: dict[str, Any] | None = None) -> RunningDuckDB:
        _process.check_start("DuckDB", overrides, cluster, catalogs, access_control)
        settings = self.check_config(overrides)
        memory, cpus = resources.get("memory"), resources.get("cpus")
        memory_bytes = _process.memory_bytes(memory) if memory else None
        storage = _process.storage("DuckDB", cluster)
        workdir = home() / "engines" / re.sub(r"[^A-Za-z0-9._-]", "_", label)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "duckdb.log").unlink(missing_ok=True)
        build = _build_dir(target.version)
        with _process.place(self.name, "DuckDB", target, WORKER, build, workdir, cluster, resources, label) as place:
            defaults: dict[str, Any] = {"max_temp_directory_size": f"{place.spill_limit(memory_bytes)}B"}
            if memory_bytes:
                defaults["memory_limit"] = f"{int(memory_bytes * MEMORY_SHARE)}B"
            cpu_ids = place.cpu_ids(cpus, "DuckDB") if cpus else None
            if cpu_ids:   # what DuckDB takes by default on a machine with that many CPUs
                defaults.update({"threads": len(cpu_ids), "async_threads": min(4 * len(cpu_ids), 256)})
            request = {
                "cpus": cpu_ids, "extensions": _extension_files(build), "defaults": defaults,
                "settings": settings, "report": [*SETTINGS, "TimeZone"],
                "allowed": [stack.STACK.warehouse, storage["uri"].rstrip("/") + "/"], "catalog": storage}
            log.info("starting DuckDB %s", target.version)
            return RunningDuckDB(target, workdir, request, {"memory": memory, "cpus": cpus}, memory_bytes, place)


ENGINE = DuckDBEngine()
