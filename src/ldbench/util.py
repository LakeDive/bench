"""Small shared helpers: workspace paths, subprocess, logging, hashing."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import subprocess
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

log = logging.getLogger("ldbench")

PACKAGE_DIR = Path(__file__).resolve().parent


def home() -> Path:
    """Workspace for generated data, stack state and build caches (default ./.ldbench)."""
    p = Path(os.environ.get("LDBENCH_HOME", ".ldbench")).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def mirrored(ref: str) -> str:
    """A default image reference (e.g. trinodb/trino, chrislusf/seaweedfs:4.55) under LDBENCH_IMAGE_REGISTRY when
    it is set, for networks that reach only a private registry: `registry.internal/mirror` turns it into
    registry.internal/mirror/trinodb/trino. Only defaults go through here; explicit image settings
    (LDBENCH_*_IMAGE, `image:` targets) are used as given."""
    prefix = os.environ.get("LDBENCH_IMAGE_REGISTRY", "").strip().rstrip("/")
    return f"{prefix}/{ref}" if prefix else ref


def run(cmd: list[str], *, check: bool = True, capture: bool = False, cwd: Path | None = None,
        env: dict[str, str] | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    log.debug("$ %s", " ".join(cmd))
    full_env = {**os.environ, **(env or {})}
    return subprocess.run(cmd, check=check, text=True, cwd=cwd, env=full_env, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)


class StopWaiting(RuntimeError):
    """Raised by a wait_until condition when waiting longer cannot help (the process exited)."""


def wait_until(fn: Callable[[], bool], timeout: float, interval: float = 1.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if fn():
                return
        except StopWaiting:
            raise
        except Exception as e:  # noqa: BLE001 - retried until timeout
            last_err = e
        time.sleep(interval)
    raise TimeoutError(f"timed out after {timeout:.0f}s waiting for {what}" + (f": {last_err}" if last_err else ""))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sha256_file(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class OfflineError(RuntimeError):
    """Raised when an operation needs a download or network lookup while offline mode is active."""


_offline_override: bool | None = None


def is_offline() -> bool:
    """True when --offline or LDBENCH_OFFLINE=1 forbids downloads and remote lookups."""
    if _offline_override is not None:
        return _offline_override
    return os.environ.get("LDBENCH_OFFLINE", "").strip().lower() in ("1", "true", "yes")


@contextmanager
def offline_mode(enabled: bool = True):
    """Enable or disable offline mode for the duration of the block."""
    global _offline_override
    prev = _offline_override
    _offline_override = enabled
    try:
        yield
    finally:
        _offline_override = prev


def stable_hash(obj: Any, length: int = 12) -> str:
    return sha256_text(json.dumps(obj, sort_keys=True, default=str))[:length]


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=False, default=str) + "\n")
    tmp.replace(path)


def read_json(path: Path) -> Any:
    """A JSON file, gzip-compressed or not (published runs keep `result.json.gz`)."""
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    return json.loads(path.read_text())


def write_json_gz(path: Path, obj: Any) -> None:
    """Compact JSON, gzip-compressed. Plan texts make up most of a run's result.json and shrink about 20x, so a
    run stays far below GitHub's 100 MB file limit, and gzip reads back in well under a second."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    data = json.dumps(obj, separators=(",", ":"), default=str).encode()
    # mtime=0: the same run gives the same bytes, so republishing an unchanged run commits nothing
    with open(tmp, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=9, mtime=0) as f:
        f.write(data)
    tmp.replace(path)


RESULT_FILES = ("result.json.gz", "result.json")


def result_file(run_dir: Path) -> Path | None:
    """The result file of a run directory: `result.json.gz` (published runs) or `result.json` (local runs)."""
    for name in RESULT_FILES:
        if (Path(run_dir) / name).is_file():
            return Path(run_dir) / name
    return None


def runtime() -> str:
    """How the stack and engines run: "docker" (containers) or "process" (images unpacked by images.py and run
    as plain processes, for machines that cannot run containers, e.g. Google Colab). LDBENCH_RUNTIME picks one;
    without it, docker when the docker CLI is installed."""
    import shutil

    rt = os.environ.get("LDBENCH_RUNTIME", "").strip().lower()
    if rt in ("docker", "process"):
        return rt
    if rt:
        raise ValueError(f"LDBENCH_RUNTIME must be docker or process, not {rt!r}")
    return "docker" if shutil.which("docker") else "process"


_GENERATED_FOOTER = re.compile(r"\s*(?:^|\s)-{3,}\s*_?Generated by \[[^\]]*\]\([^)]*\)_?\s*$", re.IGNORECASE)


def strip_generated_footer(text: str | None) -> str | None:
    """Drop a trailing "--- _Generated by [Tool](url)_" signature that coding agents add to issue bodies,
    so it does not show up as part of a run's description on the site."""
    if not text:
        return text
    return _GENERATED_FOOTER.sub("", text).rstrip() or None
