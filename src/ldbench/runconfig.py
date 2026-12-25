"""Run configuration (YAML) — what to benchmark, against which targets and variants.

Example::

    name: trino-483-vs-484
    benchmark: tpch
    scale_factor: 1
    layout: unpartitioned          # a layout from the benchmark definition (`ldbench layouts`)
    # layouts: [unpartitioned, sorted]   # or several: every target runs on every layout
    # loaders: [default, head]       # optional: who writes the datasets: the pinned loader ("default")
    #                                # and/or targets by name; every target reads every copy
    queries: all                   # or [q01, q06]
    match: "avg\\s*\\("             # optional: only queries whose SQL matches this regex
    warmup: 1                      # unmeasured executions per query
    repetitions: 3                 # measured executions per query
    rounds: 1                      # >1 alternates targets (A B A B) to spread machine noise
    profile_mode: false            # true: one profiled pass per configuration after the measurements
    storage_requests: false        # true or {warmup: 1}: count S3 requests per query in an untimed pass (storageproxy.py)
    storage_delay: null            # a name from profiles/storage/: simulate a slower object store in the whole run
    timeout: 10m                   # per-query limit
    resources: {memory: 10g, cpus: 4}   # per engine container
    cluster: {type: docker, workers: 0}  # docker | command | external, see engines/trino
    targets:
      - {name: base, source: "483"}      # engine: trino (default) or a name from `ldbench engines list`
      - name: head
        source: "github:me/trino@my-branch"
        catalog: {iceberg: {iceberg.some-property: "value"}}   # added on top of the version profile
    variants:
      - {name: default}
      - name: no-fs-cache
        config: {cache-manager.config-files: null}           # null removes a property
        session: {enable_dynamic_filtering: false}

Each target x variant pair is one "configuration" in the results.
"""

from __future__ import annotations

import difflib
import inspect
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from . import benchmarks, login, profiles, stack, tags
from .engines import get as get_engine
from .engines import need, trino_only


def _parse_source_entry(val: Any, where: str) -> dict[str, str]:
    """Validate one setting source: `{url|link, date, note}` (all optional strings, at least url/link or date)."""
    if not isinstance(val, dict):
        raise ValueError(f"setting source for {where} must be a mapping with url/link and/or date")  # noqa: TRY004
    check_keys(val, {"url", "link", "date", "note"}, f"setting source for {where}")
    url = val.get("url") or val.get("link")
    date = val.get("date")
    note = val.get("note")
    out: dict[str, str] = {}
    if url is not None and str(url).strip():
        u = str(url).strip()
        parsed = urlsplit(u)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or any(c.isspace() for c in u):
            raise ValueError(f"setting source url for {where} must be an http:// or https:// URL, not {u[:80]!r}")
        out["url"] = u
    if date is not None and str(date).strip():
        out["date"] = str(date).strip()
    if note is not None and str(note).strip():
        out["note"] = str(note).strip()
    if not out:
        raise ValueError(f"setting source for {where} must give at least a url/link or date")
    return out


def _parse_setting_sources(raw: Any, where: str = "setting_sources") -> dict[str, dict[str, str]]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{where} must be a mapping of setting name to {{url, date}}")  # noqa: TRY004
    return {str(k): _parse_source_entry(v, f"{where}.{k}") for k, v in raw.items()}


def _unwrap_mapping(mapping: dict | None, prefix: str, sources: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Unwrap inline `{value: ..., source: {url, date}}` or `{value: ..., url, date}` entries in an override dict."""
    if not mapping:
        return {}
    if not isinstance(mapping, dict):
        raise ValueError(f"{prefix} must be a mapping, not {type(mapping).__name__}")  # noqa: TRY004
    out: dict[str, Any] = {}
    for k, v in mapping.items():
        if isinstance(v, dict) and "value" in v and any(sk in v for sk in ("source", "url", "link", "date")):
            out[k] = v["value"]
            src = v["source"] if "source" in v else {sk: v[sk] for sk in ("url", "link", "date", "note") if sk in v}
            sources[f"{prefix}.{k}"] = _parse_source_entry(src, f"{prefix}.{k}")
        else:
            out[k] = v
    return out


@dataclass
class Overrides:
    catalog: dict[str, dict[str, Any]] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    session: dict[str, Any] = field(default_factory=dict)
    # JVM options: each replaces the image's jvm.config line with the same option name, or is added
    jvm: list[str] = field(default_factory=list)
    # resource group configuration (the JSON of Trino's file-based manager); the last one set wins
    resource_groups: dict | None = None
    # optional provenance (link and date) for engine settings
    setting_sources: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> Overrides:
        sources = _parse_setting_sources(d.get("setting_sources"))
        raw_cat = d.get("catalog") or {}
        if not isinstance(raw_cat, dict):
            raise ValueError(f"catalog must be a mapping, not {type(raw_cat).__name__}")  # noqa: TRY004
        catalog = {
            cat: _unwrap_mapping(props, f"catalog.{cat}", sources)
            for cat, props in raw_cat.items()
        }
        config = _unwrap_mapping(d.get("config"), "config", sources)
        session = _unwrap_mapping(d.get("session"), "session", sources)
        return cls(catalog=catalog, config=config, session=session,
                   jvm=[str(x) for x in d.get("jvm") or []],
                   resource_groups=d.get("resource_groups") or None,
                   setting_sources=sources)

    def as_dict(self) -> dict:
        return {k: v for k, v in {"catalog": self.catalog, "config": self.config, "session": self.session,
                                  "jvm": self.jvm, "resource_groups": self.resource_groups}.items() if v}


@dataclass
class TargetSpec:
    name: str
    source: str
    engine: str
    overrides: Overrides
    cluster: dict | None = None
    resources: dict[str, Any] | None = None


@dataclass
class Variant:
    name: str
    overrides: Overrides
    description: str = ""
    # access control of this variant: "inherit" (the run's), None (off) or a profile name; a variants file can so
    # run the same targets without access control and with OPA in one run
    access_control: str | None = "inherit"


@dataclass
class RunConfig:
    name: str
    benchmark: str
    scale_factor: str
    layout: str            # first layout (kept for callers that need one)
    queries: list[str]
    warmup: int
    repetitions: int
    rounds: int
    timeout: str
    resources: dict[str, Any]
    capture_plans: bool
    cluster: dict
    targets: list[TargetSpec]
    variants: list[Variant]
    # dataset keys: a layout name, or "<layout>@<target name>" for a copy written by that target
    layouts: list[str] = field(default_factory=list)
    profile_mode: bool = False
    storage_requests: bool = False
    storage_requests_warmup: int | None = None
    storage_delay: str | None = None
    # access control the engines run with: None or "opa" (an OPA server with the benchmark's policy)
    access_control: str | None = None
    plans_timing: str = "after"      # "after" (default: after last timed execution) | "before"
    reverse_rounds: bool = False     # True: reverse configuration order in every second round (A,B then B,A)
    setting_sources: dict[str, dict[str, str]] = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    def storage_request_warmup(self) -> int:
        """Warmup executions per query in the counting pass (defaults to the run's `warmup`)."""
        return self.warmup if self.storage_requests_warmup is None else self.storage_requests_warmup

    def configurations(self) -> list[tuple[TargetSpec, Variant]]:
        return [(t, v) for t in self.targets for v in self.variants]

    def access_of(self, v: Variant) -> str | None:
        """Access control profile a configuration runs with."""
        return self.access_control if v.access_control == "inherit" else v.access_control

    def access_modes(self) -> list[str | None]:
        return list(dict.fromkeys(self.access_of(v) for v in self.variants))

    def dataset_loader(self, key: str) -> TargetSpec | None:
        """The target that writes the dataset `key`, None for the pinned default loader."""
        _, _, name = key.partition("@")
        return next(t for t in self.targets if t.name == name) if name else None


def _override_keys(ov: Overrides) -> set[str]:
    """Every key form (qualified, slash-separated, and bare) that `ov` sets."""
    keys: set[str] = set()
    for k in ov.config:
        keys.update((f"config.{k}", f"config / {k}", str(k)))
    for k in ov.session:
        keys.update((f"session.{k}", f"session / {k}", str(k)))
    for cat, props in ov.catalog.items():
        for k in props:
            keys.update((f"catalog.{cat}.{k}", f"catalog / {cat} / {k}", str(k)))
    for opt in ov.jvm:
        k = str(opt).split("=", 1)[0]
        keys.update((f"jvm.{k}", f"jvm / {k}", k))
    if ov.resource_groups:
        keys.add("resource_groups")
    return keys


def _combine(a: Overrides, b: Overrides) -> Overrides:
    catalog = {k: dict(v) for k, v in a.catalog.items()}
    for name, props in b.catalog.items():
        catalog.setdefault(name, {}).update(props)
    overridden = _override_keys(b)
    kept_sources = {k: v for k, v in a.setting_sources.items() if k not in overridden}
    return Overrides(catalog, {**a.config, **b.config}, {**a.session, **b.session}, [*a.jvm, *b.jvm],
                     b.resource_groups or a.resource_groups,
                     {**kept_sources, **b.setting_sources})


def merged_overrides(t: TargetSpec, v: Variant, benchmark: dict | None = None) -> Overrides:
    """Settings of a configuration: the benchmark's own, then the target's, then the variant's."""
    return _combine(_combine(Overrides.from_dict(benchmark or {}), t.overrides), v.overrides)


def access_control_mode(value) -> str | None:
    """Name of an access control profile (profiles/access/), or None for no access control."""
    v = str(value or "").strip().lower()
    if v in ("", "none", "off", "false", "no", "defaults"):
        return None
    profiles.access_control(v)  # raises for unknown names
    return v


def access_family(mode: str | None) -> str | None:
    """What queries name in `requires:`: the family of an access control profile (e.g. "opa")."""
    return profiles.access_control(mode)["family"] if mode else None


def check_access_control(modes: list[str | None], engines: list[str]) -> None:
    """ValueError when one of the engines cannot run with one of the access control modes."""
    if any(modes):
        named = [set(p["engines"]) for m in modes if m and (p := profiles.access_control(m))["engines"] != "any"]
        supported = set.intersection(*named) if named else None   # None: any engine with the capability
        unsupported = sorted(e for e in engines if (supported is not None and e not in supported)
                             or "access_control" not in get_engine(e).capabilities)
        if unsupported:
            raise ValueError(f"access control {', '.join(m for m in modes if m)} is supported for "
                             + ("engines with the capability access_control" if supported is None
                                else f"engines {sorted(supported)}") + f", not {unsupported}")


def access_settings(bench: benchmarks.Benchmark, mode: str | None, engine: str = "trino") -> dict | None:
    """What `engine` needs to start with access control `mode`: the profile (`per_engine` can name another one for
    an engine), `policy` (path of the benchmark's policy file for the profile's family; None: the engine's permissive
    default policy) and `rules` (the same rules in neutral form, see engines/base.py; None: no user is restricted)."""
    if not mode:
        return None
    prof = profiles.access_control(mode)
    prof = dict(profiles.access_control((prof.get("per_engine") or {}).get(engine, mode)))
    ours = bench.access_control.get(prof["family"]) or {}
    prof["policy"] = str(bench.resolve_file(ours["policy"], f"access_control.{prof['family']}.policy")) if ours.get("policy") else None
    prof["rules"] = yaml.safe_load(bench.resolve_file(ours["rules"], f"access_control.{prof['family']}.rules").read_text()) if ours.get("rules") else None
    return prof


def select_queries(bench: benchmarks.Benchmark, sf: str, queries, match: str | None,
                   access_control: str | None = None) -> list[str]:
    """`queries`: "all", a named subset ("quick"), tags ("tag:window,tag:recursive"), "q01,q06" or a mix (comma
    separated or a list); `match`: regex searched (case-insensitive) in the
    canonical SQL, e.g. "avg\\s*\\(" for every query that computes an average. Queries that need another access
    control mode than `access_control` are left out (with "all" and subsets) or rejected (when listed)."""
    runnable = bench.queries_for(access_family(access_control))
    items = [q.strip() for q in queries.split(",") if q.strip()] if isinstance(queries, str) else list(queries or [])
    if not items or items == ["all"]:
        selected = list(runnable)
    else:
        # ids, named subsets ("quick") and tags ("tag:window"); subsets and tags only bring runnable queries
        selected = []
        for item in items:
            if item in (bench.subsets or {}):
                selected += [q for q in bench.subsets[item]["queries"] if q in runnable]
            elif item.startswith("tag:"):
                selected += [q for q in tags.tagged(bench.name, item[4:]) if q in runnable]
            else:
                selected.append(item)
        selected = list(dict.fromkeys(selected))
    unknown = set(selected) - set(bench.queries)
    if unknown:
        raise ValueError(f"unknown {bench.name} queries: {sorted(unknown)}")
    blocked = [q for q in selected if q not in runnable]
    if blocked:
        need = sorted({bench.user_queries[q]["requires"] for q in blocked})
        raise ValueError(f"{bench.name} queries {blocked} need access control {', '.join(need)}, "
                         f"the run has {access_control or 'none'}")
    if not selected:
        raise ValueError(f"no {bench.name} query matches the selection {queries!r}"
                         + ("" if access_control else " (queries that need access control are left out)"))
    if match:
        rx = re.compile(match, re.IGNORECASE)
        selected = [q for q in selected if rx.search(bench.query(q, sf).canonical_sql)]
        if not selected:
            raise ValueError(f"no {bench.name} query matches {match!r}")
    return selected


def _default_cluster(targets: list[TargetSpec]) -> dict:
    """Without a `cluster:` the run is on docker here, unless every target names its Kubernetes cluster: datasets are
    then built on the first one, next to the namespace's storage."""
    if all((t.cluster or {}).get("type") == "kubernetes" for t in targets):
        return targets[0].cluster
    return {"type": "docker", "workers": 0}


def check_cluster(engine, cluster: dict | None) -> None:
    """ValueError for a cluster only some engines can be deployed on, before its stack or servers are started."""
    kind = (cluster or {}).get("type")
    if kind in ("kubernetes", "command") and kind not in engine.capabilities:
        raise ValueError(f"the engine {engine.name} does not support a {kind} cluster (cluster.type: {kind})")


def check_stack(engine, cluster: dict | None = None) -> None:
    """The engine's own check, when it has one. An older plugin's does not ask for the cluster."""
    if hook := getattr(engine, "check_stack", None):
        hook(*([cluster] if inspect.signature(hook).parameters else []))


def _storage_requests(d: dict) -> tuple[bool, int | None]:
    """Parse `storage_requests`: bool or `{warmup: N}`."""
    val = d.get("storage_requests")
    if val is None or val is False:
        return False, None
    if val is True:
        return True, None
    if isinstance(val, dict):
        check_keys(val, {"warmup"}, "storage_requests")
        w = val.get("warmup")
        if w is not None and (isinstance(w, bool) or not isinstance(w, int) or w < 0):
            raise ValueError("storage_requests.warmup must be a non-negative integer")
        return True, w
    raise ValueError("storage_requests must be true, false, or a mapping with warmup")


def _storage_delay(d: dict, capabilities: dict[str, frozenset[str]]) -> str | None:
    """The run's storage delay profile, after checking that the storage proxy can sit where it is needed."""
    delay = d.get("storage_delay") or None
    requests_, _ = _storage_requests(d)
    if not delay and not requests_:
        return None
    clusters = [d.get("cluster"), *(t.get("cluster") for t in d.get("targets") or [] if isinstance(t, dict))]
    kinds = {(c or {}).get("type", "docker") for c in clusters if c is not None}
    if delay and (stack.EXTERNAL or kinds - {"docker", "process"}):
        raise ValueError("storage_delay needs the local storage and a cluster that ldbench starts "
                         "on this machine (docker or process)")
    if requests_ and (kinds - {"docker", "process", "command"}):
        raise ValueError("storage_requests needs a cluster that ldbench starts (docker, process or command), "
                         f"not {', '.join(sorted(kinds - {'docker', 'process', 'command'}))}")
    if d.get("replay") or d.get("load"):
        raise ValueError("storage_requests and storage_delay do not work with load tests and replays: they need one "
                         "query at a time")
    around = sorted(e for e, c in capabilities.items() if "storage_proxy" not in c)
    if around:
        raise ValueError(f"storage_requests and storage_delay do not work with the engine {', '.join(around)}: it would "
                         "read past the storage proxy")
    if delay:
        profiles.storage_delay(delay)   # raises for unknown names
    return delay


_OVERRIDE_KEYS = {"catalog", "config", "session", "jvm", "resource_groups", "setting_sources"}
TARGET_KEYS = {"name", "source", "label", "engine", "cluster", "resources", *_OVERRIDE_KEYS}
VARIANT_KEYS = {"name", "description", "access_control", *_OVERRIDE_KEYS}
RUN_KEYS = {
    "name", "description", "engine", "benchmark", "scale_factor", "layout", "layouts", "loaders", "queries", "match",
    "warmup", "repetitions", "rounds", "reverse_rounds", "timeout", "resources", "cluster", "targets", "variants",
    "access_control", "capture_plans", "plans_timing", "setting_sources", "profile_mode", "storage_requests",
    "storage_delay", "telemetry", "load", "replay",
    # labels and records: they do not change what is measured
    "kind", "preset", "profile", "manifest", "request", "annotations"}


def check_keys(d: dict, known: set[str], where: str) -> None:
    """ValueError for a setting that nothing reads. Without it a typo such as `sesion:` would measure the defaults.
    Keys that start with `x-` are free, e.g. for YAML anchors."""
    if not isinstance(d, dict):
        raise ValueError(f"{where} must be a mapping of settings, not {str(d)[:60]!r}")   # noqa: TRY004  callers report ValueError
    for k in d:
        if k not in known and not str(k).startswith("x-"):
            near = difflib.get_close_matches(str(k), sorted(known), 1)
            raise ValueError(f"unknown setting {str(k)[:60]!r} in {where}; "
                             + (f"did you mean {near[0]!r}?" if near else f"known: {', '.join(sorted(known))}"))


def check_variants(variants: list | None) -> None:
    for v in variants or []:
        check_keys(v, VARIANT_KEYS, f"variant {v.get('name')}" if isinstance(v, dict) else "a variant")


def from_dict(d: dict) -> RunConfig:
    check_keys(d, RUN_KEYS, "the run config")
    for t in d.get("targets") or []:
        if isinstance(t, dict):
            check_keys(t, TARGET_KEYS, f"target {t.get('name') or t.get('source')}")
    check_variants(d.get("variants"))
    login.check(d.get("cluster"), "cluster")
    for t in d.get("targets") or []:
        if isinstance(t, dict):
            login.check(t.get("cluster"), f"target {t.get('name') or t.get('source')}")
    bench = benchmarks.load(d.get("benchmark", "tpch"))
    sf = benchmarks.format_sf(d.get("scale_factor", 1))
    access = access_control_mode(d.get("access_control"))
    engine = d.get("engine", "trino")
    targets = []
    for i, t in enumerate(d.get("targets") or []):
        if isinstance(t, (str, int)):
            t = {"source": str(t)}
        targets.append(TargetSpec(name=str(t.get("name") or t["source"]), source=str(t["source"]),
                                  engine=t.get("engine", engine), overrides=Overrides.from_dict(t),
                                  cluster=t.get("cluster"), resources=t.get("resources")))
    if not targets:
        raise ValueError("a run needs at least one target")

    if len({t.name for t in targets}) != len(targets):
        raise ValueError("target names must be unique")
    engines = {t.name: t.engine for t in targets}
    capabilities = {name: get_engine(name).capabilities for name in engines.values()}   # unknown engines fail here
    for t in targets:
        check_cluster(get_engine(t.engine), t.cluster or d.get("cluster"))
        if getattr(get_engine(t.engine), "single_node", False) and (t.cluster or d.get("cluster") or {}).get("workers"):
            raise ValueError(f"{t.engine} runs on a single node; target {t.name} cannot have workers")
    if "kubernetes" not in [(c or {}).get("type") for c in (d.get("cluster"), *(t.cluster for t in targets))]:
        for t in targets:   # else the stack is the one in the namespace, which start() finds later
            check_stack(get_engine(t.engine), t.cluster or d.get("cluster"))
    if d.get("load"):
        need("concurrent_sessions", "load tests run", engines)
    if d.get("replay"):
        trino_only("a replay runs", engines)
    variants = [Variant(str(v["name"]), Overrides.from_dict(v), v.get("description", ""),
                        access_control_mode(v["access_control"]) if "access_control" in v else "inherit")
                for v in (d.get("variants") or [{"name": "default"}])]
    modes = list(dict.fromkeys(access if v.access_control == "inherit" else v.access_control for v in variants))
    # every query that at least one configuration can run; configurations skip the ones they cannot
    families = {access_family(m) for m in modes}
    queries = [q for q in select_queries(bench, sf, d.get("queries", "all"), d.get("match"),
                                         next((m for m in modes if m), None))
               if (bench.user_queries.get(q) or {}).get("requires") in families | {None}]
    check_access_control(modes, list(capabilities))
    names = d.get("layouts") or [d.get("layout")]
    if isinstance(names, str):
        names = [x.strip() for x in names.split(",") if x.strip()]
    layouts = list(dict.fromkeys(bench.layout(n).name for n in names))
    layout = layouts[0]
    loaders = d.get("loaders") or ["default"]
    if isinstance(loaders, str):
        loaders = [x.strip() for x in loaders.split(",") if x.strip()]
    target_names = {t.name for t in targets}
    unknown = [x for x in loaders if x != "default" and x not in target_names]
    if unknown:
        raise ValueError(f"loaders {unknown} are neither `default` nor target names {sorted(target_names)}")
    trino_only("datasets are written", {x: engines[x] for x in loaders if x != "default"})
    layouts = [lay if loader == "default" else f"{lay}@{loader}" for lay in layouts for loader in dict.fromkeys(loaders)]
    sr_enabled, sr_warmup = _storage_requests(d)
    plans_timing = str(d.get("plans_timing", "after")).strip().lower()
    if plans_timing not in ("after", "before"):
        raise ValueError(f"plans_timing must be 'after' or 'before', not {d.get('plans_timing')!r}")
    reverse_rounds = bool(d.get("reverse_rounds", False))
    run_sources = _parse_setting_sources(d.get("setting_sources"))
    return RunConfig(
        name=d.get("name") or " vs ".join(t.name for t in targets),
        benchmark=bench.name, scale_factor=sf, layout=layout,
        queries=queries, warmup=int(d.get("warmup", 1)), repetitions=int(d.get("repetitions", 3)),
        rounds=int(d.get("rounds", 1)), timeout=str(d.get("timeout", "10m")),
        resources=dict(d["resources"]) if isinstance(d.get("resources"), dict) else (
            {} if "resources" in d and d["resources"] is None else {"memory": "10g"}),
        capture_plans=bool(d.get("capture_plans", True)),
        cluster=d.get("cluster") or _default_cluster(targets),
        targets=targets, variants=variants, layouts=layouts, profile_mode=bool(d.get("profile_mode")),
        storage_requests=sr_enabled, storage_requests_warmup=sr_warmup,
        storage_delay=_storage_delay(d, capabilities),
        access_control=access, plans_timing=plans_timing, reverse_rounds=reverse_rounds,
        setting_sources=run_sources, raw=d,
    )


def load(path: Path) -> RunConfig:
    return from_dict(yaml.safe_load(Path(path).read_text()))
