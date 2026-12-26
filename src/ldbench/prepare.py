"""Prepare a run's engines, packages, images and generator tools ahead of time, and verify them before an
offline run starts.

`ldbench prepare <run.yaml>` inspects a run config:
* `--list` shows every package, extension, container image and generator tool needed (name, version, size,
  source) without downloading or building anything;
* without `--list`, it downloads packages into the shared cache ($LDBENCH_HOME/cache/packages/) so packages
  shared by several engines (such as pyarrow for DuckDB and DataFusion) are fetched once, verifies SHA-256
  hashes, builds the engines, pulls needed container images and prepares generator tools;
* `--from-dir <folder>` installs packages, extensions and generator tools strictly from local files without
  touching PyPI or the internet.

`preflight_offline()` runs before the first engine starts when `--offline` or `LDBENCH_OFFLINE=1` is set:
if any required image, engine build, extension, installed file or cached package is missing or has a changed
hash, it stops immediately and names the file or image.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from . import benchmarks, dataset, images, stack, storageproxy
from .engines import _process, datafusion, duckdb
from .engines import get as get_engine
from .engines.trino import OPA_IMAGE
from .engines.trino import profiler as trino_profiler
from .engines.trino import target as trino_target
from .runconfig import RunConfig
from .util import OfflineError, is_offline, log, run, runtime


@dataclass
class Artifact:
    kind: str            # package | extension | image | tool | target
    name: str
    version: str
    size: int | None     # bytes when known, else None
    source: str          # URL, image ref, or local path
    used_by: list[str] = field(default_factory=list)


def format_size(size: int | None) -> str:
    if size is None:
        return "-"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _local_image_size(image: str) -> int | None:
    if runtime() == "process":
        return None
    out = run(["docker", "image", "inspect", "-f", "{{.Size}}", image], check=False, capture=True)
    if out.returncode == 0 and (out.stdout or "").strip().isdigit():
        return int(out.stdout.strip())
    return None


def _remote_content_length(url: str) -> int | None:
    if is_offline():
        return None
    try:
        r = requests.head(url, timeout=15, allow_redirects=True)
        if r.ok and r.headers.get("Content-Length", "").isdigit():
            return int(r.headers["Content-Length"])
    except requests.RequestException:
        pass
    return None


def _trino_image_ref(spec: str, *, allow_network: bool) -> tuple[str, str | None]:
    """Return `(version_label, image_ref_or_None)` for a Trino target spec."""
    s = spec.strip()
    if s == "external":
        return "external", None
    if s == "latest":
        if not allow_network:
            raise OfflineError("offline mode requires an exact Trino release version instead of 'latest'")
        n = trino_target.latest_release()
        return str(n), f"{trino_target.OFFICIAL_IMAGE}:{n}"
    m = re.match(r"^(?:release:|trino:)?(\d+)$", s)
    if m:
        n = int(m.group(1))
        return str(n), f"{trino_target.OFFICIAL_IMAGE}:{n}"
    if s.startswith("image:"):
        ref = s[len("image:"):]
        return ref.rsplit(":", 1)[-1] if ":" in ref.rsplit("/", 1)[-1] else "image", ref
    return s, None


def _supporting_images(cfg: RunConfig) -> list[tuple[str, str, str]]:
    """(name, image_ref, used_by) of non-engine images needed to run `cfg`."""
    out: list[tuple[str, str, str]] = []
    ctype = (cfg.cluster or {}).get("type", "docker")
    if ctype == "external":
        return out
    if ctype in ("docker", "process") and not stack.EXTERNAL:
        out.append(("seaweedfs", stack.SEAWEEDFS_IMAGE, "stack"))
        out.append(("iceberg-rest", stack.REST_CATALOG_IMAGE, "stack"))
    if any(cfg.access_modes()) and any(t.engine == "trino" for t in cfg.targets):
        out.append(("opa", OPA_IMAGE, "access-control"))
    if (ctype != "command" and (cfg.storage_requests or cfg.storage_delay)
            and not (cfg.storage_requests and stack.EXTERNAL and not cfg.storage_delay)):
        out.append(("storage-proxy", storageproxy.IMAGE, "storage-proxy"))
    return out


def _resolve_exact_version(engine_name: str, spec: str, *, allow_network: bool) -> str:
    s = str(spec).strip()
    if s == "latest":
        if not allow_network:
            raise OfflineError(f"offline mode requires an exact {engine_name} version instead of 'latest'")
        return _process.latest_release(engine_name)
    return s


def list_artifacts(cfg: RunConfig, *, from_dir: Path | None = None,
                   include_tools: bool = True) -> list[Artifact]:
    """List every package, extension, container image and generator tool needed for `cfg` without downloading
    or building anything. Shared packages (such as pyarrow across DuckDB and DataFusion) appear once."""
    allow_network = from_dir is None and not is_offline()
    artifacts: list[Artifact] = []
    by_key: dict[tuple[str, str, str], Artifact] = {}

    def add(kind: str, name: str, version: str, size: int | None, source: str, user: str) -> None:
        key = (kind, name, version)
        if key in by_key:
            if user not in by_key[key].used_by:
                by_key[key].used_by.append(user)
            return
        art = Artifact(kind, name, version, size, source, [user])
        by_key[key] = art
        artifacts.append(art)

    for t in cfg.targets:
        if t.engine == "trino":
            ver, ref = _trino_image_ref(t.source, allow_network=allow_network)
            if ref:
                add("image", "trino", ver, _local_image_size(ref), ref, t.name)
            elif ver != "external":
                add("target", "trino", ver, None, t.source, t.name)
        elif t.engine == "duckdb":
            ver = duckdb._checked_version(_resolve_exact_version("duckdb", t.source, allow_network=allow_network))
            for pkg, pver in duckdb.packages_for(ver).items():
                info = _process.wheel_info(pkg, pver, from_dir=from_dir)
                add("package", pkg, pver, info["size"], info["source"], f"duckdb ({t.name})")
            plat = duckdb.extension_platform()
            for ext in duckdb.EXTENSIONS:
                url = f"{duckdb.EXTENSION_REPOSITORY}/v{ver}/{plat}/{ext}.duckdb_extension.gz"
                cache_name = duckdb._extension_cache_name(ver, plat, ext)
                if from_dir is not None:
                    found = duckdb._find_extension_in_dir(from_dir, ver, plat, ext)
                    size = found.stat().st_size if found else None
                    source = str(found) if found else f"missing in {from_dir}"
                else:
                    cached = _process.cached_file(cache_name)
                    size = cached[0].stat().st_size if cached else _remote_content_length(url)
                    source = url
                add("extension", f"duckdb:{ext}", ver, size, source, f"duckdb ({t.name})")
        elif t.engine == "datafusion":
            ver = datafusion._checked_version(
                _resolve_exact_version("datafusion", t.source, allow_network=allow_network))
            for pkg, pver in datafusion.packages_for(ver).items():
                info = _process.wheel_info(pkg, pver, from_dir=from_dir)
                add("package", pkg, pver, info["size"], info["source"], f"datafusion ({t.name})")
        else:
            add("target", t.engine, str(t.source), None, f"{t.engine}:{t.source}", t.name)

    for name, ref, used_by in _supporting_images(cfg):
        tag = ref.rsplit(":", 1)[-1] if ":" in ref.rsplit("/", 1)[-1] else "latest"
        add("image", name, tag, _local_image_size(ref), ref, used_by)

    if (cfg.profile_mode and (cfg.cluster or {}).get("type", "docker") == "docker"
            and any(t.engine == "trino" for t in cfg.targets)):
        url = trino_profiler.async_profiler_url()
        asprof = trino_profiler.async_profiler_path() / "bin" / "asprof"
        size = asprof.stat().st_size if asprof.is_file() else _remote_content_length(url)
        add("tool", "async-profiler", trino_profiler.ASYNC_PROFILER_VERSION, size, url, "profile-mode")

    if include_tools and (cfg.cluster or {}).get("type", "docker") != "external":
        bench = benchmarks.load(cfg.benchmark)
        ds_bench = benchmarks.load(bench.dataset_name)
        g = ds_bench.generator or {}
        tool = g.get("tool")
        if tool and tool not in ("ldbench", "download"):
            tver = str(g["version"])
            info = _process.wheel_info(tool, tver, from_dir=from_dir)
            add("tool", tool, tver, info["size"], info["source"], f"dataset:{ds_bench.name}")
        elif tool == "download":
            add("dataset", ds_bench.name, str(g.get("version", "")), None, str(g.get("url", "")),
                f"dataset:{ds_bench.name}")

    return artifacts


def format_table(artifacts: list[Artifact]) -> str:
    if not artifacts:
        return "nothing to prepare"
    rows = [(a.kind, a.name, a.version, format_size(a.size), a.source, ", ".join(a.used_by)) for a in artifacts]
    headers = ("KIND", "NAME", "VERSION", "SIZE", "SOURCE", "USED BY")
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    lines = [
        "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip(),
        "  ".join("-" * widths[i] for i in range(len(headers))),
    ]
    for r in rows:
        lines.append("  ".join(r[i].ljust(widths[i]) for i in range(len(headers))).rstrip())
    return "\n".join(lines)


def prepare_run(cfg: RunConfig, *, from_dir: Path | None = None,
                include_tools: bool = True) -> dict[str, Any]:
    """Download/verify packages (into the shared cache, or from `from_dir`), build engine environments, pull
    needed container images and prepare generator tools."""
    prepared_targets: dict[str, Any] = {}
    for t in cfg.targets:
        log.info("preparing target %s (%s %s)", t.name, t.engine, t.source)
        if t.engine == "duckdb":
            resolved = duckdb.ENGINE.resolve(t.source, from_dir=from_dir)
        elif t.engine == "datafusion":
            resolved = datafusion.ENGINE.resolve(t.source, from_dir=from_dir)
        else:
            resolved = get_engine(t.engine).resolve(t.source)
        prepared_targets[t.name] = resolved

    prepared_images: list[str] = []
    for _, ref, _ in _supporting_images(cfg):
        if ref not in prepared_images:
            trino_target.ensure_image(ref)
            prepared_images.append(ref)

    prepared_tools: list[str] = []
    if (cfg.profile_mode and (cfg.cluster or {}).get("type", "docker") == "docker"
            and any(t.engine == "trino" for t in cfg.targets)):
        trino_profiler._async_profiler()
        prepared_tools.append(f"async-profiler=={trino_profiler.ASYNC_PROFILER_VERSION}")
    if include_tools and (cfg.cluster or {}).get("type", "docker") != "external":
        bench = benchmarks.load(cfg.benchmark)
        ds_bench = benchmarks.load(bench.dataset_name)
        g = ds_bench.generator or {}
        tool = g.get("tool")
        if tool and tool not in ("ldbench", "download"):
            tver = str(g["version"])
            dataset.ensure_tool(tool, tver, from_dir=from_dir)
            prepared_tools.append(f"{tool}=={tver}")

    return {"targets": prepared_targets, "images": prepared_images, "tools": prepared_tools,
            "packages_dir": str(_process.packages_dir())}


def _check_local_image(ref: str) -> None:
    if runtime() == "process":
        if not images.is_cached(ref):
            raise OfflineError(f"image {ref} is not cached locally for the process runtime; "
                               "run `ldbench prepare` first")
        return
    if not trino_target._image_exists_locally(ref):
        raise OfflineError(f"Docker image {ref} is not available locally; run `ldbench prepare` first")


def preflight_offline(cfg: RunConfig, *, build_dataset: bool = False) -> None:
    """Verify BEFORE the first engine starts that every required image, engine build, extension, installed file
    and cached package exists and has not been modified. Raises OfflineError or ValueError naming the missing
    or changed file/image."""
    for t in cfg.targets:
        if t.engine == "trino":
            s = t.source.strip()
            if s == "external":
                continue
            if s == "latest" or s.startswith(("pr:", "pr-base:")):
                raise OfflineError(f"target {t.name} ({s!r}) cannot be resolved in offline mode; "
                                   "use an exact release version or local image")
            _, ref = _trino_image_ref(s, allow_network=False)
            if ref:
                _check_local_image(ref)
            elif trino_target._parse_git(s):
                url, git_ref, repo = trino_target._parse_git(s)
                if repo in trino_target.UPSTREAM_REPOS and re.fullmatch(r"\d+", git_ref):
                    _check_local_image(f"{trino_target.OFFICIAL_IMAGE}:{int(git_ref)}")
                else:
                    commit = trino_target._commit_of(url, git_ref)
                    _check_local_image(f"ldbench/trino:git-{commit[:12]}")
            elif s.startswith("tarball:"):
                loc = s[len("tarball:"):]
                if re.match(r"^https?://", loc):
                    raise OfflineError(f"target {t.name}: offline mode forbids downloading {loc}")
                p = Path(loc).expanduser().resolve()
                if not p.is_file():
                    raise OfflineError(f"target {t.name}: missing tarball file {p}")
        elif t.engine == "duckdb":
            ver = duckdb._checked_version(_resolve_exact_version("duckdb", t.source, allow_network=False))
            _process.verify_build(duckdb._build_dir(ver))
        elif t.engine == "datafusion":
            ver = datafusion._checked_version(_resolve_exact_version("datafusion", t.source, allow_network=False))
            _process.verify_build(datafusion._build_dir(ver))
        else:
            get_engine(t.engine).resolve(t.source)

    for _, ref, _ in _supporting_images(cfg):
        _check_local_image(ref)

    if (cfg.profile_mode and (cfg.cluster or {}).get("type", "docker") == "docker"
            and any(t.engine == "trino" for t in cfg.targets)):
        asprof = trino_profiler.async_profiler_path() / "bin" / "asprof"
        if asprof.is_symlink() or not asprof.is_file():
            raise OfflineError(f"async-profiler is not cached locally (missing {asprof}); "
                               "run `ldbench prepare` first")

    if build_dataset and (cfg.cluster or {}).get("type", "docker") != "external":
        bench = benchmarks.load(cfg.benchmark)
        ds_bench = benchmarks.load(bench.dataset_name)
        g = ds_bench.generator or {}
        tool = g.get("tool")
        if tool and tool not in ("ldbench", "download"):
            tver = str(g["version"])
            _process.verify_build(dataset.tool_dir(tool, tver))
        elif tool == "download":
            raise OfflineError(f"offline mode forbids downloading raw data for {ds_bench.name}; "
                               "build the dataset first")
