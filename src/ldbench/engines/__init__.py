"""Engine registry: the built-in engines, and plugins that installed packages announce as entry points of the
group `ldbench.engines` (`myengine = "my_package.ldbench_engine:ENGINE"`).

A built-in engine is a sub-package that exposes ENGINE. A plugin cannot take a built-in name. Installing a plugin
is a decision of whoever runs this ldbench: its code runs with the harness's rights. Requests never reach one
(request.ENGINES).
"""

from __future__ import annotations

import re
from importlib import import_module
from importlib.metadata import EntryPoint, entry_points

from .base import Engine

GROUP = "ldbench.engines"
_ENGINES = {"trino": "ldbench.engines.trino", "duckdb": "ldbench.engines.duckdb",
            "datafusion": "ldbench.engines.datafusion"}
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")   # used in paths (overrides/<engine>/) and reports


def _plugins(name: str | None = None) -> list[EntryPoint]:
    return sorted(entry_points(group=GROUP, **({"name": name} if name else {})), key=lambda ep: (ep.name, ep.value))


def get(name: str) -> Engine:
    if name in _ENGINES:
        return import_module(_ENGINES[name]).ENGINE
    found = _plugins(name) if _NAME.fullmatch(name) else []
    if not found:
        raise ValueError(f"unknown engine {name!r}; available: {available()}")
    if len(found) > 1:
        raise ValueError(f"engine {name!r} is announced by several packages: {', '.join(map(origin, found))}")
    try:
        engine = found[0].load()
    except Exception as e:
        raise ValueError(f"engine {name!r} ({origin(found[0])}) cannot be loaded: {type(e).__name__}: {e}") from e
    if getattr(engine, "name", None) != name:
        raise ValueError(f"engine {name!r} ({origin(found[0])}) calls itself {getattr(engine, 'name', None)!r}; "
                         "the entry point and the engine need the same name")
    return engine


def available() -> list[str]:
    return sorted({*_ENGINES, *(ep.name for ep in _plugins() if _NAME.fullmatch(ep.name))})


def origin(ep: EntryPoint) -> str:
    return f"{ep.dist.name} {ep.dist.version}" if ep.dist else ep.value


def listing() -> list[dict]:
    """Every engine and every announced plugin, also those that cannot be used (`error` says why)."""
    out = []
    for name, where, ignored in [(n, "built-in", None) for n in sorted(_ENGINES)] + [
            (ep.name, origin(ep), "ignored: the name of a built-in engine" if ep.name in _ENGINES else
             None if _NAME.fullmatch(ep.name) else "ignored: not a valid engine name") for ep in _plugins()]:
        row = {"name": name, "origin": where, "error": ignored}
        if not ignored:
            try:
                engine = get(name)
                row.update(sql_dialect=engine.sql_dialect, capabilities=sorted(engine.capabilities))
            except (ValueError, ImportError, AttributeError, TypeError) as e:
                row["error"] = str(e)
        out.append(row)
    return out


def need(capability: str, what: str, used: dict[str, str]) -> None:
    """Refuse a feature that an engine of the run cannot do; `used`: target name -> engine."""
    without = [f"{target} ({engine})" for target, engine in used.items() if capability not in get(engine).capabilities]
    if without:
        raise ValueError(f"{what} only with engines that have the capability {capability}, not with "
                         f"{', '.join(without)}")


def trino_only(what: str, used: dict[str, str]) -> None:
    """Refuse a feature that only exists for Trino; `used`: target name -> engine."""
    other = [f"{target} ({engine})" for target, engine in used.items() if engine != "trino"]
    if other:
        raise ValueError(f"{what} only with the engine trino, not with {', '.join(other)}")
