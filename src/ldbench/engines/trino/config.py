"""Render version-specific Trino configuration (catalog files + config.properties)."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from ... import stack as _stack

PROFILES = Path(__file__).with_name("profiles.yaml")


def load_profiles() -> dict:
    return yaml.safe_load(PROFILES.read_text())


def placeholders() -> dict[str, str]:
    STACK = _stack.STACK   # read at render time: a cluster profile can choose the stack (stack.configure)
    own_keys = STACK.engine_access_key is None
    return {
        "s3_endpoint": _stack.engine_s3_endpoint(),
        "s3_access_key": STACK.access_key if own_keys else STACK.engine_access_key,
        "s3_secret_key": STACK.secret_key if own_keys else STACK.engine_secret_key,
        "s3_region": STACK.region, "s3_region_without_endpoint": "" if STACK.s3_endpoint_internal else STACK.region,
        "s3_path_style": str(STACK.path_style).lower(),
        "s3_tls": str(not STACK.s3_endpoint_internal.startswith("http://")).lower(),
        "catalog_uri": STACK.catalog_uri_internal, "warehouse": STACK.warehouse,
        "raw_bucket": STACK.raw_bucket,
    }


def merge(base: dict[str, Any], *overlays: dict[str, Any] | None) -> dict[str, Any]:
    """Merge property maps; a None value removes the property."""
    out = dict(base)
    for ov in overlays:
        for k, v in (ov or {}).items():
            if v is None:
                out.pop(k, None)
            else:
                out[k] = v
    return out


def profile_properties(section: dict, version: int | None) -> tuple[dict[str, Any], list[str]]:
    entries = section.get("when") or []
    if version is None:
        # Unknown version (custom image without a detectable version): newest profile wins.
        chosen = entries[-1:]
    else:
        chosen = [e for e in entries if Version(str(version)) in SpecifierSet(e["versions"])]
    props = merge(dict(section.get("base") or {}), *[e["properties"] for e in chosen])
    return props, [e["versions"] for e in chosen]


def _fill(props: dict[str, Any]) -> dict[str, str]:
    """Placeholders filled in. A property whose placeholder is empty is left out: without an endpoint Trino uses AWS
    S3, without keys the AWS credential chain."""
    ph = placeholders()
    out = {k: (str(v), str(v).format(**ph)) for k, v in props.items()}
    return {k: filled for k, (v, filled) in out.items() if filled or not v}


def render_catalogs(version: int | None, catalogs: list[str], overrides: dict[str, dict] | None
                    ) -> tuple[dict[str, dict[str, str]], dict[str, list[str]]]:
    prof = load_profiles()
    out, applied = {}, {}
    for name in catalogs:
        props, used = profile_properties(prof["catalogs"][name], version)
        out[name] = _fill(merge(props, (overrides or {}).get(name)))
        applied[name] = used
    return out, applied


def parse_properties(text: str) -> dict[str, str]:
    props = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "!")) or "=" not in line:
            continue
        k, _, v = line.partition("=")
        props[k.strip()] = v.strip()
    return props


def format_properties(props: dict[str, str]) -> str:
    return "".join(f"{k}={v}\n" for k, v in props.items())


def _jvm_key(option: str) -> str:
    """What identifies a JVM option: -XX:Name for -XX:+Name / -XX:-Name / -XX:Name=v, -Dname for -Dname=v,
    -Xmx / -Xms / -Xss, else the option itself."""
    m = re.match(r"^-XX:[+-]?([A-Za-z0-9_]+)", option)
    if m:
        return "-XX:" + m.group(1)
    m = re.match(r"^(-D[^=]+)=", option)
    if m:
        return m.group(1)
    m = re.match(r"^(-Xm[sx]|-Xss)", option)
    return m.group(1) if m else option


def render_jvm(image_jvm: str, options: list[str] | None) -> str | None:
    """The image's jvm.config with `options` applied (None: keep the image's file)."""
    if not options:
        return None
    lines = [ln.strip() for ln in image_jvm.splitlines() if ln.strip()]
    for opt in options:
        key = _jvm_key(opt)
        idx = [i for i, ln in enumerate(lines) if _jvm_key(ln) == key]
        if idx:
            lines[idx[0]] = opt
            for i in reversed(idx[1:]):
                del lines[i]
        else:
            lines.append(opt)
    return "\n".join(lines) + "\n"


def render_config(version: int | None, image_defaults: dict[str, str], overrides: dict | None) -> dict[str, str]:
    prof = load_profiles()
    props, _ = profile_properties(prof.get("config") or {}, version)
    return {k: str(v) for k, v in merge(copy.copy(image_defaults), props, overrides).items()}


def check_supported(version: int | None) -> None:
    minimum = load_profiles().get("min_version")
    if version is not None and minimum and version < minimum:
        raise ValueError(f"Trino {version} is older than the oldest supported version {minimum} "
                         "(no Iceberg REST catalog support)")
