"""Cluster profile: what a run's cluster looked like, so runs on different configurations can be compared.

`discover(running)` reads what a running Trino shows about itself (every field is marked `discovered`):

* version, environment, uptime (`/v1/info`) and nodes (`system.runtime.nodes`);
* per node: processors, memory and JVM flags (jmx `java.lang:type=OperatingSystem` and `Runtime`);
* memory pool sizes (jmx `trino.memory`);
* catalogs and their connectors (`system.metadata.catalogs`);
* every session property default (`SHOW SESSION`; many reflect config properties: memory limits, join
  distribution, task concurrency);
* the resource group tree with its live limits (jmx `trino.execution.resourcegroups`), and with
  `resource_groups_db: <catalog>.<schema>` the tables of the database-backed resource group manager
  (groups and selectors);
* caches, detected from the jmx beans that exist (file system cache, memory blob cache, metastore caches).

A running cluster does not show config.properties, catalog properties, file-based selectors or cache sizes;
`provided(annotations, base)` adds what the user gives (files and text, marked `provided`). Secret-looking keys
are masked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import requests
import yaml

from .telemetry import group_name
from .util import log

SECRET = re.compile(r"(secret|password|passwd|pwd|token|key|credential|auth)", re.IGNORECASE)
_URL_SECRET = re.compile(r"((?:password|passwd|pwd|secret|token)=)[^&;\s\"']+", re.IGNORECASE)
_URL_USERINFO = re.compile(r"(://[^:/@\s]+:)[^@/\s]+@")
_RG_LIVE = {"runningqueries", "queuedqueries", "node", "object_name", "memoryusage", "cpuusage",
            "waitingqueuedqueries", "eligiblesubgroups"}
CACHE_KINDS = {
    "filesystem cache": re.compile(r"(filesystem\.alluxio|filesystem\.cache|alluxio|fs\.cache)"),
    "memory blob cache": re.compile(r"blob\.cache\.memory"),
    "metastore cache": re.compile(r"cachinghivemetastore|cachingmetastore|metastore.*cach"),
    "metadata cache": re.compile(r"(metadata|statistics|table).*cache"),
}


def mask(text: str) -> str:
    """Masks values of secret-looking keys in properties / JSON / YAML text."""
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\s*\"?([A-Za-z0-9_.\-]+)\"?\s*[=:]\s*)(.*)$", line)
        if m and SECRET.search(m.group(2)) and m.group(3).strip():
            line = m.group(1) + "***"
        # credentials inside values, e.g. jdbc:...?password=x or https://user:pw@host
        line = _URL_USERINFO.sub(r"\1***@", _URL_SECRET.sub(r"\1***", line))
        out.append(line)
    return "\n".join(out)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _ident(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*", name or ""):
        raise ValueError(f"not a catalog.schema name: {name!r}")
    return ".".join(_quote(p) for p in name.split("."))


def _jvm_args(text: str) -> list[str]:
    args = [a.strip() for a in str(text or "").strip("[]").split(", ") if a.strip()]
    return sorted(re.sub(r"^(-D[^=]*(?:secret|password|token|key)[^=]*=).*$", r"\1***", a, flags=re.IGNORECASE)
                  for a in args if not a.startswith("-agentpath"))   # sorted: the JVM reports them in any order


def discover(running, resource_groups_db: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"errors": []}

    def err(what: str, e: Exception) -> None:
        out["errors"].append(f"{what}: {str(e)[:200]}")

    access = running.access
    try:
        r = requests.get(f"{running.base_url}/v1/info", auth=access.http_auth(), verify=access.verify, timeout=15,
                         headers={"X-Trino-User": access.user})
        info = r.json() if r.ok else {}
        out["version"] = (info.get("nodeVersion") or {}).get("version")
        out["environment"] = info.get("environment")
        out["uptime"] = info.get("uptime")
    except (requests.RequestException, ValueError) as e:
        err("/v1/info", e)
    from .engines.trino import Identity

    session = running.session(None, {}, None, query_info=False,
                              identity=Identity(source="ldbench-telemetry", catalog="system", schema="runtime"))

    def rows(sql: str) -> tuple[list[str], list[tuple]]:
        res = session.execute(sql)
        return [c.lower() for c in (res.columns or [])], res.rows or []

    try:
        try:
            _, nodes = rows("SELECT node_id, http_uri, node_version, coordinator, state FROM system.runtime.nodes")
            out["nodes"] = [{"node": n[0], "version": n[2], "coordinator": bool(n[3]), "state": n[4]} for n in nodes]
            out["workers"] = sum(1 for n in nodes if not n[3] and str(n[4]).lower() == "active")
        except Exception as e:  # noqa: BLE001
            err("nodes", e)
        try:
            _, cats = rows("SELECT catalog_name, connector_name FROM system.metadata.catalogs ORDER BY 1")
            out["catalogs"] = {str(c): str(k) for c, k in cats}
        except Exception as e:  # noqa: BLE001
            err("catalogs", e)
        try:
            cols, props = rows("SHOW SESSION")
            i_name, i_default = cols.index("name"), cols.index("default")
            out["session_defaults"] = {str(p[i_name]): p[i_default] for p in props}
        except Exception as e:  # noqa: BLE001
            err("SHOW SESSION", e)
        has_jmx = "jmx" in (out.get("catalogs") or {})
        if has_jmx:
            _discover_jmx(rows, out, err)
        else:
            out["errors"].append("no jmx catalog: JVM, memory pools, resource groups and caches are not discovered")
        if resource_groups_db:
            groups = {}
            for table in ("resource_groups_global_properties", "resource_groups", "selectors", "exact_match_source_selectors"):
                try:
                    cols, rs = rows(f"SELECT * FROM {_ident(resource_groups_db)}.{_quote(table)}")
                    groups[table] = [dict(zip(cols, r)) for r in rs]
                except Exception as e:  # noqa: BLE001
                    err(f"resource groups db {table}", e)
            out["resource_groups_db"] = groups
    finally:
        session.close()
    return out


def _discover_jmx(rows, out: dict, err) -> None:
    try:
        _, names = rows("SELECT table_name FROM jmx.information_schema.tables WHERE table_schema = 'current'")
        tables = sorted(r[0] for r in names)
    except Exception as e:  # noqa: BLE001
        err("jmx tables", e)
        return
    per_node: dict[str, dict] = {}
    try:
        cols, rs = rows('SELECT node, availableprocessors, totalmemorysize FROM jmx.current."java.lang:type=operatingsystem"')
        for node, cpus, mem in rs:
            per_node.setdefault(node, {}).update({"processors": cpus, "memory_bytes": mem})
    except Exception as e:  # noqa: BLE001
        err("operating system", e)
    try:
        cols, rs = rows('SELECT node, inputarguments FROM jmx.current."java.lang:type=runtime"')
        for node, args in rs:
            per_node.setdefault(node, {})["jvm"] = _jvm_args(args)
    except Exception as e:  # noqa: BLE001
        err("runtime", e)
    try:
        cols, rs = rows('SELECT node, maxbytes FROM jmx.current."trino.memory:name=general,type=memorypool"')
        for node, mx in rs:
            per_node.setdefault(node, {})["general_pool_bytes"] = mx
    except Exception as e:  # noqa: BLE001
        err("memory pool", e)
    out["node_details"] = per_node
    groups = {}
    for t in [t for t in tables if t.startswith("trino.execution.resourcegroups:") and "type=internalresourcegroup" in t]:
        try:
            cols, rs = rows(f"SELECT * FROM jmx.current.{_quote(t)}")
            if rs:   # the configured limits, not the counters
                groups[group_name(t)] = {c: v for c, v in zip(cols, rs[0]) if c not in _RG_LIVE and "." not in c
                                         and re.search(r"limit|max|scheduling|quota", c) and "usage" not in c}
        except Exception as e:  # noqa: BLE001
            err(t, e)
    out["resource_groups"] = groups   # only groups with jmxExport: true show their limits in JMX
    caches: dict[str, list[str]] = {}
    for t in tables:
        for kind, rx in CACHE_KINDS.items():
            if rx.search(t):
                caches.setdefault(kind, []).append(t)
                break
    out["caches_detected"] = caches


def provided(annotations: dict | None, base: Path | None = None) -> dict[str, Any]:
    """What the user gives about the cluster (run config `annotations`): files are read and stored with the run
    (secret-looking keys masked), text as is."""
    a = annotations or {}
    out: dict[str, Any] = {}
    base = base or Path(".")

    def read(p) -> dict:
        """A file path (CLI), or the text itself (a request's form field): JSON / YAML is also kept parsed."""
        value = str(p)
        inline = "\n" in value or value.lstrip().startswith(("{", "["))
        path = None if inline else (base / value).expanduser()
        text = mask(value if inline else path.read_text())
        parsed = None
        try:
            if inline or path.suffix in (".json", ".yaml", ".yml"):
                parsed = yaml.safe_load(text)   # YAML is a superset of JSON
        except yaml.YAMLError:
            parsed = None
        if not isinstance(parsed, (dict, list)):
            parsed = None
        return {"file": None if inline else path.name, "text": text[:200_000],
                **({"parsed": parsed} if parsed is not None else {})}

    for key in ("resource_groups", "config_properties", "jvm_config"):
        if a.get(key):
            out[key] = read(a[key])
    if a.get("catalog_config"):
        files = a["catalog_config"] if isinstance(a["catalog_config"], list) else [a["catalog_config"]]
        out["catalog_config"] = [read(f) for f in files]
    for key in ("caching", "cluster_notes"):
        if a.get(key):
            out[key] = str(a[key])[:2000]
    return out


def build(running, annotations: dict | None = None, base: Path | None = None) -> dict[str, Any]:
    """`cluster_profile` of a configuration: discovered and provided parts. `running` None: the engine cannot show
    anything about itself (no `cluster_profile` capability), only the provided part is known."""
    a = annotations or {}
    disc = None
    if running is not None:
        try:
            disc = running.cluster_profile(a)
        except Exception as e:  # noqa: BLE001 - a profile never fails a run
            log.warning("cluster profile discovery failed: %s", e)
            disc = {"errors": [str(e)[:300]]}
    return {"discovered": disc, "provided": provided(a, base)}


def flatten(profile: dict | None) -> dict[str, str]:
    """Flat key -> value view for diffs between runs (large text is hashed into a short marker)."""
    import hashlib

    out: dict[str, str] = {}

    def walk(v: Any, prefix: str) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                if k in ("errors", "uptime", "nodes", "text"):
                    continue
                walk(x, f"{prefix}.{k}" if prefix else str(k))
        elif isinstance(v, list):
            out[prefix] = ", ".join(map(str, v)) if all(not isinstance(x, (dict, list)) for x in v) else \
                hashlib.sha256(json.dumps(v, sort_keys=True, default=str).encode()).hexdigest()[:10]
        else:
            out[prefix] = str(v)

    walk(profile or {}, "")
    return out


def diff(profiles: dict[str, dict]) -> list[dict]:
    """Fields whose values differ between runs: {key, values: {run: value}}."""
    flat = {rid: flatten(p) for rid, p in profiles.items()}
    keys = sorted({k for f in flat.values() for k in f})
    rows = []
    for k in keys:
        vals = {rid: f.get(k) for rid, f in flat.items()}
        if len(set(vals.values())) > 1:
            rows.append({"key": k, "values": vals})
    return rows
