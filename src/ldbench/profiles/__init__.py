"""Reviewed, named choices for shared runs.

Requests from the GitHub/GitLab form or an issue can only pick names defined here:

* ``clusters/<name>.yaml``  where and how Trino runs (runner, nodes, memory, scale factors)
* ``presets.yaml``          how many warmups / repetitions / rounds
* ``variants/<name>.yaml``  sets of settings to run every target with
* ``access/<name>.yaml``    access control the engines run with (e.g. OPA with or without batch endpoints)
* ``load/<name>.yaml``      concurrent-user load tests (user levels, duration per level)
* ``storage/<name>.yaml``   how long a simulated object store takes to answer (storageproxy.py; run configs only)

Set ``LDBENCH_PROFILES_DIR`` to overlay private on-prem profiles on top of the built-in ones
without forking or modifying this repository (zero-conflict upstream upgrades). With ``LDBENCH_OWN_PROFILES`` set,
only the cluster profiles of that directory count: a private install must not offer the machines of the hosted service.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

import yaml

DIR = Path(__file__).resolve().parent


def _dirs() -> list[Path]:
    out = [DIR]
    extra = os.environ.get("LDBENCH_PROFILES_DIR")
    if extra:
        p = Path(extra).expanduser().resolve()
        if p.is_dir() and p != DIR:
            out.append(p)
    return out


@cache
def clusters() -> dict[str, dict]:
    out = {}
    for base in _dirs()[1:] if os.environ.get("LDBENCH_OWN_PROFILES") else _dirs():
        sub = base / "clusters"
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.yaml")):
            d = yaml.safe_load(p.read_text())
            if d["name"] != p.stem:
                raise ValueError(f"{p}: name must match the file name")
            out[d["name"]] = d
    return dict(sorted(out.items()))


@cache
def presets() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for base in _dirs():
        f = base / "presets.yaml"
        if f.is_file():
            out.update(yaml.safe_load(f.read_text()) or {})
    return out


@cache
def variants() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for base in _dirs():
        sub = base / "variants"
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.yaml")):
            out[p.stem] = yaml.safe_load(p.read_text())
    return dict(sorted(out.items()))


@cache
def access_controls() -> dict[str, dict]:
    out = {}
    for base in _dirs():
        sub = base / "access"
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.yaml"), key=lambda x: x.stem):
            d = yaml.safe_load(p.read_text())
            if d["name"] != p.stem:
                raise ValueError(f"{p}: name must match the file name")
            out[d["name"]] = d
    return dict(sorted(out.items()))


@cache
def load_presets() -> dict[str, dict]:
    out = {}
    for base in _dirs():
        sub = base / "load"
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.yaml")):
            d = yaml.safe_load(p.read_text())
            if d["name"] != p.stem:
                raise ValueError(f"{p}: name must match the file name")
            out[d["name"]] = d
    return dict(sorted(out.items(), key=lambda kv: max(kv[1]["users"])))


@cache
def storage_delays() -> dict[str, dict]:
    out = {}
    for base in _dirs():
        sub = base / "storage"
        if not sub.is_dir():
            continue
        for p in sorted(sub.glob("*.yaml")):
            out[p.stem] = _checked_delay(p, yaml.safe_load(p.read_text()))
    return dict(sorted(out.items()))


def _checked_delay(path: Path, d: dict) -> dict:
    if d.get("name") != path.stem:
        raise ValueError(f"{path}: name must match the file name")
    if not str(d.get("source") or "").strip():
        raise ValueError(f"{path}: say where the numbers come from (`source`)")
    points = d.get("first_byte_ms") or {}
    if not all(isinstance(x, (int, float)) for kv in points.items() for x in kv):
        raise ValueError(f"{path}: first_byte_ms maps percentiles to milliseconds")
    order = sorted(points)
    values = [points[p] for p in order]
    if len(order) < 2 or (order[0], order[-1]) != (0, 100) or values != sorted(values) or values[0] < 0:
        raise ValueError(f"{path}: first_byte_ms needs percentiles from 0 to 100 with values that never decrease")
    if not isinstance(d.get("bandwidth_mib_s"), (int, float)) or d["bandwidth_mib_s"] <= 0:
        raise ValueError(f"{path}: bandwidth_mib_s must be above 0")
    if not isinstance(d.get("seed"), int) or d["seed"] < 0:
        raise ValueError(f"{path}: seed must be a whole number of at least 0")
    return d


def storage_delay(name: str) -> dict:
    if name not in storage_delays():
        raise ValueError(f"unknown storage delay {name!r}; available: {', '.join(storage_delays())}")
    return storage_delays()[name]


def access_control(name: str) -> dict:
    if name not in access_controls():
        raise ValueError(f"unknown access control {name!r}; available: none, {', '.join(access_controls())}")
    return access_controls()[name]


def cluster(name: str) -> dict:
    if name not in clusters():
        raise ValueError(f"unknown cluster profile {name!r}; available: {', '.join(clusters())}")
    return clusters()[name]


def scale_factors(profile: dict, benchmark: str) -> list[str]:
    """Scale factors a profile allows for a benchmark (a list for all, or a map per benchmark)."""
    from ..benchmarks import format_sf

    sfs = profile["scale_factors"]
    if isinstance(sfs, dict):
        sfs = sfs.get(benchmark, [])
    return [format_sf(x) for x in sfs]
