"""Execute a run: every target x variant against one dataset, with warmup, repetitions and
rounds, collecting timings, engine metrics, plans and validation into one results file."""

from __future__ import annotations

import re
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import __version__, benchmarks, dataset, machine, progress, runconfig, stack, validate
from .engines import get as get_engine
from .engines.base import ResolvedTarget
from .plans import plan_hash
from .runconfig import RunConfig, TargetSpec, Variant, access_family, access_settings, merged_overrides
from .stats import summarize
from .util import PACKAGE_DIR, log, run, sha256_text, stable_hash, write_json

RESULTS_SCHEMA_VERSION = 1
RESULT_ROWS_KEPT = 1000


def _telemetry_setting(value) -> dict | None:
    """`telemetry:` of a run config: true, false, or {interval: 5s}."""
    if not value:
        return None
    return {"interval": "5s"} if value is True else dict(value)


def _harness_info() -> dict:
    out = run(["git", "-C", str(PACKAGE_DIR), "rev-parse", "HEAD"], capture=True, check=False)
    dirty = run(["git", "-C", str(PACKAGE_DIR), "status", "--porcelain"], capture=True, check=False)
    return {"version": __version__, "commit": (out.stdout or "").strip() or None,
            "dirty": bool((dirty.stdout or "").strip())}


def _sum_stats(parts: list[dict]) -> dict:
    out: dict[str, Any] = {}
    for p in parts:
        for k, v in p.items():
            if isinstance(v, (int, float)):
                out[k] = out.get(k, 0) + v
            elif k == "inputs":
                out.setdefault("inputs", []).extend(v)
    return out


@dataclass
class QueryRecord:
    config_id: str
    query: str
    sql: str
    override: dict | None
    executions: list[dict] = field(default_factory=list)
    status: str = "ok"
    error: str | None = None
    validation: dict | None = None
    result: dict | None = None
    plan: dict | None = None

    def as_dict(self) -> dict:
        measured = [e for e in self.executions if not e["warmup"] and e.get("ok")]
        summary = {"wall_ms": summarize([e["wall_ms"] for e in measured])}
        # every numeric engine statistic gets a summary, so any metric can be compared
        keys = sorted({k for e in measured for k, v in e["stats"].items() if isinstance(v, (int, float))})
        for m in keys:
            s = summarize([e["stats"][m] for e in measured if isinstance(e["stats"].get(m), (int, float))])
            if s:
                summary[m] = s
        return {
            "config_id": self.config_id, "query": self.query, "status": self.status, "error": self.error,
            "sql_sha256": sha256_text(self.sql)[:16], "sql": self.sql, "override": self.override,
            "validation": self.validation, "result": self.result, "plan": self.plan,
            "summary": summary, "executions": self.executions,
        }


# Errors that only mean "the cluster is still settling" (seen right after startup on some
# versions); the statement is retried and the attempt is not measured.
TRANSIENT_ERRORS = ("NO_NODES_AVAILABLE",)
TRANSIENT_ATTEMPTS, TRANSIENT_PAUSE = 6, 5


def is_transient(e: Exception) -> bool:
    return any(t in str(e) for t in TRANSIENT_ERRORS)


def _execute_statement(session, stmt: str):
    for attempt in range(TRANSIENT_ATTEMPTS):
        try:
            return session.execute(stmt)
        except Exception as e:
            if attempt == TRANSIENT_ATTEMPTS - 1 or not is_transient(e):
                raise
            log.info("transient error (%s), retrying", str(e)[:120])
            time.sleep(TRANSIENT_PAUSE)


def _execute_query(session, q: benchmarks.Query) -> tuple[float, dict, list[list[tuple]], list[str]]:
    wall, stats, result_sets, ids = 0.0, [], [], []
    for stmt in q.statements:
        r = _execute_statement(session, stmt)
        wall += r.wall_ms
        stats.append(r.engine_stats)
        if r.query_id:
            ids.append(r.query_id)
        if r.columns and re.match(r"^\s*(with|select|\()", stmt, re.IGNORECASE):
            result_sets.append(r.rows or [])
    return wall, _sum_stats(stats), result_sets, ids


def plan_joins(text: str) -> dict[str, int]:
    """Join operators of a distributed plan by kind and distribution, e.g. {"InnerJoin REPLICATED": 3, "SemiJoin
    PARTITIONED": 1}: shows whether row filters with sub-queries turn into broadcast or partitioned semi joins."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.search(r"\b(\w*Join)\[", line)
        if m:
            dist = re.search(r"distribution = (\w+)", line)
            key = f"{m.group(1)} {dist.group(1)}" if dist else m.group(1)
            out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items()))


def _capture_plan(session, q: benchmarks.Query) -> dict | None:
    texts = []
    for stmt in q.statements:
        if re.match(r"^\s*(with|select|\()", stmt, re.IGNORECASE):
            texts.append(session.explain(stmt) or "")
        else:
            session.execute(stmt, fetch=False)  # e.g. CREATE VIEW in TPC-H Q15
    if not texts:
        return None
    text = "\n\n".join(texts)
    return {"hash": plan_hash(text), "text": text, "joins": plan_joins(text)}


def _dataset_summary(manifest: dict) -> dict:
    return dict(manifest)  # includes SHOW CREATE TABLE per table, so the applied layout is visible


# ---------------------------------------------------------------- one configuration (shared by every run kind)
class Configuration:
    """A started cluster for one target x variant x layout: its settings, the record that goes into
    result.json `configurations`, sessions per user and, when asked for, the telemetry sampler."""

    def __init__(self, config_id: str, running, schema: str | None, props: dict, access_mode: str | None,
                 record: dict):
        self.id = config_id
        self.running = running
        self.schema = schema
        self.props = props
        self.access_mode = access_mode
        self.record = record
        self.storage_proxy = None   # storageproxy.Proxy while one runs
        self.telemetry: list[dict] = []
        self.telemetry_info: dict = {}
        self.sampler = None
        self._sessions: dict = {}
        self._extra: list = []
        self._lock = threading.Lock()

    def session(self, user: str | None = None):
        """The cached session of `user` (one per user: with access control the user selects row filters and
        column masks). For one thread; concurrent drivers use new_session()."""
        if user not in self._sessions:
            self._sessions[user] = self.running.session(self.schema, self.props, user)
        return self._sessions[user]

    def new_session(self, user: str | None = None, identity=None, impersonate: bool = False, props: dict | None = None,
                    query_info: bool = True):
        """A session of its own (closed with the configuration), e.g. one per virtual user."""
        s = self.running.session(self.schema, {**self.props, **(props or {})}, user, identity=identity,
                                 impersonate=impersonate, query_info=query_info)
        with self._lock:
            self._extra.append(s)
        return s

    def opa_request_count(self) -> int | None:
        return self.running.opa_request_count() if hasattr(self.running, "opa_request_count") else None

    def close(self) -> None:
        for s in [*self._sessions.values(), *self._extra]:
            try:
                s.close()
            except Exception as e:  # noqa: BLE001
                log.debug("session close: %s", e)


@contextmanager
def open_configuration(config_id: str, t: TargetSpec, v: Variant, target: ResolvedTarget,
                       bench: benchmarks.Benchmark, cluster: dict, resources: dict, timeout: str,
                       schema: str | None, access_mode: str | None, layout: str | None = None,
                       catalogs: tuple[str, ...] = ("iceberg",), label: str | None = None,
                       telemetry: dict | None = None, extra_session: dict | None = None,
                       cluster_profile: dict | None = None, storage_proxy: dict | None = None):
    """Start a fresh cluster with the configuration's settings (benchmark < target < variant), yield it, stop it.
    `telemetry` ({interval: 5s}) samples the cluster in the background while the block runs (needs the jmx
    catalog for most metrics: it is added to `catalogs` on clusters ldbench starts). `cluster_profile`
    ({annotations, base}) records what the cluster shows about itself plus what the user provided.
    `storage_proxy` ({delay, round, count}) puts the storage proxy between the engine and the storage."""
    if storage_proxy:
        from . import storageproxy

        with (storageproxy.running(storage_proxy.get("delay"), storage_proxy.get("round", 0),
                                   storage_proxy.get("count", False)) as proxy,
              open_configuration(config_id, t, v, target, bench, cluster, resources, timeout, schema, access_mode,
                                 layout, catalogs, label, telemetry, extra_session, cluster_profile) as conf):
            conf.storage_proxy = proxy
            yield conf
        return
    ov = merged_overrides(t, v, bench.overrides)
    engine = get_engine(t.engine)
    if telemetry and "jmx" not in catalogs:
        catalogs = (*catalogs, "jmx")
    not_applied: dict = {}
    if (cluster or {}).get("type") == "external":
        # an existing cluster keeps its own config, catalogs, JVM and resource groups: only session properties
        # apply; what the benchmark or variant would have set is recorded instead of failing the run
        not_applied = {k: v for k, v in ov.as_dict().items() if k != "session"}
        ov = runconfig.Overrides(session=ov.session)
    running = engine.start(target, ov.as_dict(), resources, catalogs=catalogs, label=label or config_id,
                           cluster=cluster, access_control=access_settings(bench, access_mode))
    props = {"query_max_execution_time": timeout, **ov.session, **(extra_session or {})}
    version = target.version
    if version == "external":
        version = ((running.effective_config or {}).get("cluster") or {}).get("version") or "unknown"
    record = {
        "id": config_id, "target": t.name, "variant": v.name, "layout": layout, "engine": t.engine,
        "target_spec": t.source, "version": version,
        "version_number": target.version_number if target.version_number is not None else _version_number(version),
        "image": target.image, "source": target.source,
        "variant_description": v.description, "overrides": ov.as_dict(),
        "session": props, "access_control": access_mode,
        "effective_config": running.effective_config,
    }
    if not_applied:
        record["overrides_not_applied"] = not_applied
    conf = Configuration(config_id, running, schema, props, access_mode, record)
    sampler = None
    try:
        if cluster_profile is not None:
            from . import clusterprofile

            record["cluster_profile"] = clusterprofile.build(running, cluster_profile.get("annotations"),
                                                             cluster_profile.get("base"))
        if telemetry:
            from .telemetry import Sampler

            sampler = Sampler(running, interval=telemetry.get("interval", "5s"))
            sampler.start()
            conf.sampler = sampler
        yield conf
    finally:
        if sampler:
            sampler.stop()
            conf.telemetry, conf.telemetry_info = sampler.samples, sampler.info()
        conf.close()
        running.stop()


def _version_number(version: str | None) -> int | None:
    m = re.match(r"^(\d{3,4})", str(version or ""))
    return int(m.group(1)) if m else None


def measure_query(conf: Configuration, bench: benchmarks.Benchmark, q: benchmarks.Query, rec: QueryRecord,
                  rnd: int, warmup: int, repetitions: int, capture_plans: bool, sf: str) -> None:
    """Warmup and measured executions of one query on one configuration, with plan capture (once) and answer
    validation (first execution). Errors end the query's executions in this configuration."""
    session = conf.session(q.user)
    if capture_plans and rec.plan is None:
        try:
            rec.plan = _capture_plan(session, q)
        except Exception as e:  # noqa: BLE001
            rec.plan = {"error": str(e)[:1000]}
    for i in range(warmup + repetitions):
        warm = i < warmup
        opa_before = conf.opa_request_count()
        try:
            wall, stats, result_sets, ids = _execute_query(session, q)
            opa_after = conf.opa_request_count() if opa_before is not None else None
            if opa_after is not None:  # policy queries this query sent to OPA
                stats["opa_requests"] = opa_after - opa_before
        except Exception as e:  # noqa: BLE001
            rec.status, rec.error = "error", str(e)[:2000]
            rec.executions.append({"round": rnd, "rep": i, "warmup": warm, "ok": False})
            log.warning("%s %s failed: %s", conf.id, q.id, str(e)[:300])
            return
        rec.executions.append({"round": rnd, "rep": i, "warmup": warm, "ok": True,
                               "wall_ms": round(wall, 3), "query_ids": ids, "stats": stats})
        if rec.validation is None:
            rows = [r for rs in result_sets for r in rs]
            rec.result = {"rows": len(rows), "fingerprint": validate.fingerprint(rows),
                          "sample": [[validate.norm_cell(c) for c in r] for r in rows[:3]]}
            if len(rows) <= RESULT_ROWS_KEPT:  # full result for diagnosing mismatches
                rec.result["data"] = [[validate.norm_cell(c) for c in r] for r in rows]
            rec.validation = validate.validate(bench, q.id, sf, result_sets)
            if rec.validation["status"] == "mismatch":
                rec.status = "wrong_result"


def prepare(cfg: RunConfig) -> tuple[benchmarks.Benchmark, dict[str, ResolvedTarget], dict[str, dict]]:
    """Benchmark, resolved targets and dataset manifests of a run. On clusters ldbench starts the datasets must be
    built (shared Iceberg catalog; starts the storage stack). On an existing cluster (`cluster.type: external`)
    the tables live in `cluster.catalog`.`cluster.schema` there and are loaded once if missing."""
    bench = benchmarks.load(cfg.benchmark)
    if (cfg.cluster or {}).get("type") == "external":
        return bench, *_external_datasets(cfg, bench)
    resolved: dict[str, ResolvedTarget] = {}
    for t in cfg.targets:
        log.info("resolving target %s = %s", t.name, t.source)
        resolved[t.name] = get_engine(t.engine).resolve(t.source)
    manifests = {}
    for lay in cfg.layouts:
        ds = dataset.dataset_id(bench.name, cfg.scale_factor, lay, resolved)
        manifests[lay] = dataset.get_manifest(ds)
        if not manifests[lay]:
            raise RuntimeError(f"dataset {ds.key} is not built; run `ldbench dataset build --benchmark "
                               f"{bench.name} --sf {cfg.scale_factor} --layout {ds.layout}` first")
    stack.ensure_up()
    return bench, resolved, manifests


def external_schema(cluster: dict, bench: str, sf: str, layout: str) -> str:
    return cluster.get("schema") or f"lakedive_{bench}_sf{sf}_{layout}".replace("-", "_").replace(".", "_")


def _external_datasets(cfg: RunConfig, bench: benchmarks.Benchmark) -> tuple[dict, dict]:
    import os

    from . import external
    from .engines.trino import external_access

    cl = cfg.cluster
    bad = [t.name for t in cfg.targets if t.source != "external"]
    if bad:
        raise ValueError(f"an existing (external) cluster runs one version: targets must be `external`, not {bad}")
    acc = external_access(cl)
    host = cl.get("url") or os.environ.get(cl.get("url_env") or "TRINO_HOST", "")
    if not host:
        raise ValueError("an external cluster needs `url` (or `url_env`)")
    catalog = cl.get("catalog") or "iceberg"
    disc = external.discover_cluster(host, catalog, acc.user, acc.password, verify=acc.verify)
    if disc.get("cluster_busy"):
        log.warning("the cluster reports %s running queries; timings may be noisy", disc.get("running_queries_at_start"))
    manifests = {}
    for lay in cfg.layouts:
        schema = external_schema(cl, bench.name, cfg.scale_factor, lay)
        external.ensure_external_dataset(host, catalog, schema, bench, cfg.scale_factor, lay, disc, acc.user,
                                         password=acc.password, verify=acc.verify, no_load=bool(cl.get("no_load")),
                                         staging_uri=cl.get("staging_uri") or os.environ.get("LDBENCH_STAGING_URI"),
                                         staging_catalog=cl.get("staging_catalog")
                                         or os.environ.get("LDBENCH_STAGING_CATALOG"))
        manifests[lay] = {"id": f"{catalog}.{schema}", "schema": schema, "catalog": catalog, "external": True,
                          "layout": {"name": lay, "description": f"tables of {catalog}.{schema} on the cluster"},
                          "tables": {}, "generator": {}, "loader": {}}
    return {t.name: get_engine(t.engine).resolve("external") for t in cfg.targets}, manifests


def describe_machine(cfg: RunConfig, record: dict | None = None) -> dict:
    """The machine of a run; for an external cluster what the cluster reported (`record`: a configuration)."""
    if (cfg.cluster or {}).get("type") == "external" and record:
        cl = (record.get("effective_config") or {}).get("cluster") or {}
        env = cl.get("environment") or "external"
        # no coordinator URL: the display is published with the run, and an internal address is nobody's business
        display = f"External Trino {record.get('version')} {env} ({cl.get('workers', '?')}w/{cl.get('nodes', '?')}n)"
        return {"display": display, "fingerprint": stable_hash(["external", env, cl.get("url"), cl.get("nodes")], 12),
                "profile": cfg.raw.get("profile") or f"external-{env}", "external": True}
    return machine.describe(storage=storage_settings(cfg), topology={
        "profile": cfg.raw.get("profile"),
        "cluster": {k: v for k, v in cfg.cluster.items() if k not in ("deploy", "teardown", "url", "password")},
        "resources": cfg.resources})


def storage_settings(cfg: RunConfig) -> dict | None:
    """The simulated storage delay of a run as its result records it; None without one."""
    if not cfg.storage_delay:
        return None
    from .storageproxy import described

    return described(cfg.storage_delay)


def proxy_settings(cfg: RunConfig, rnd: int = 0) -> dict | None:
    """open_configuration's `storage_proxy` for a measured run: only a simulated delay needs the proxy there."""
    return {"delay": cfg.storage_delay, "round": rnd} if cfg.storage_delay else None


def _planned_queries(cfg: RunConfig, bench: benchmarks.Benchmark, t: TargetSpec, v: Variant) -> list[str]:
    """The queries a configuration measures (those that need access control it lacks are left out)."""
    family = access_family(cfg.access_of(v))
    out = []
    for qid in cfg.queries:
        try:
            q = bench.query(qid, cfg.scale_factor, t.engine)
        except Exception:  # noqa: BLE001 - counted; the measurement loop reports the problem
            out.append(qid)
            continue
        if not q.requires or q.requires == family:
            out.append(qid)
    return out


def run_benchmark(cfg: RunConfig, output_dir: Path) -> Path:
    started = time.time()
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)) + "-" + stable_hash(cfg.raw, 6)
    bench, resolved, manifests = prepare(cfg)

    configurations: dict[str, dict] = {}
    records: dict[tuple[str, str], QueryRecord] = {}
    telemetry: dict[str, list] = {}
    telemetry_cfg = _telemetry_setting(cfg.raw.get("telemetry"))

    multi_layout = len(cfg.layouts) > 1
    plan = [(tv, lay) for tv in cfg.configurations() for lay in cfg.layouts]
    planned = {i: _planned_queries(cfg, bench, t, v) for i, ((t, v), _lay) in enumerate(plan)}
    prog = progress.get()
    prog.plan(sum(len(q) for q in planned.values()) * cfg.rounds, cfg.rounds, len(plan))
    prog.phase("measuring")
    for rnd in range(cfg.rounds):
        for i, ((t, v), lay) in enumerate(plan):
            manifest = manifests[lay]
            config_id = f"{t.name}/{v.name}" + (f"/{lay}" if multi_layout else "")
            target = resolved[t.name]
            mode = cfg.access_of(v)
            log.info("round %d/%d: %s (%s %s)", rnd + 1, cfg.rounds, config_id, t.engine, target.version)
            prog.at(round=rnd + 1, configuration=config_id, index=i + 1)
            left = len(planned[i])   # units of this configuration not counted yet (a failed start skips them)
            try:
                opened = open_configuration(config_id, t, v, target, bench, t.cluster or cfg.cluster, cfg.resources,
                                            cfg.timeout, manifest["schema"], mode, layout=lay,
                                            telemetry=telemetry_cfg,
                                            cluster_profile={"annotations": cfg.raw.get("annotations")}
                                            if telemetry_cfg else None,
                                            storage_proxy=proxy_settings(cfg, rnd))
                conf = opened.__enter__()
            except Exception as e:  # noqa: BLE001
                log.error("could not start %s: %s", config_id, e)
                configurations.setdefault(config_id, {"id": config_id, "target": t.name, "variant": v.name,
                                                      "layout": lay, "start_error": str(e)[:2000]})
                prog.advance(left)
                continue
            configurations[config_id] = conf.record
            try:
                for qid in cfg.queries:
                    q = bench.query(qid, cfg.scale_factor, t.engine)
                    if q.requires and q.requires != access_family(mode):
                        continue  # needs access control this configuration does not have
                    rec = records.setdefault((config_id, qid), QueryRecord(config_id, qid, q.sql, q.override))
                    if rec.status == "error":
                        left -= 1
                        prog.advance(1)
                        continue
                    prog.at(round=rnd + 1, configuration=config_id, index=i + 1, query=qid)
                    measure_query(conf, bench, q, rec, rnd, cfg.warmup, cfg.repetitions, cfg.capture_plans,
                                  cfg.scale_factor)
                    left -= 1
                    prog.advance(1)
                    log.info("  %s %s %s", qid, rec.status,
                             f"{rec.executions[-1].get('wall_ms', 0):.0f} ms" if rec.executions else "")
            except Exception:  # noqa: BLE001
                log.error("run of %s aborted:\n%s", config_id, traceback.format_exc())
            finally:
                opened.__exit__(None, None, None)
                prog.advance(max(left, 0))   # an aborted configuration's remaining queries
            if conf.telemetry:
                telemetry.setdefault(config_id, []).append({"round": rnd, "info": conf.telemetry_info,
                                                            "samples": conf.telemetry})

    profile = None
    if cfg.profile_mode:
        # after every measurement, on fresh clusters, so the timings above are unaffected
        from .profiling import run_profile_pass

        prog.phase("profiling")
        profile = run_profile_pass(cfg, bench, resolved, manifests, output_dir / run_id)

    storage_requests = None
    if cfg.storage_requests:
        # after every measurement too, so the timed runs never go through a proxy that only counts
        from .storageproxy import run_count_pass

        prog.phase("profiling", "storage requests")
        storage_requests = run_count_pass(cfg, bench, resolved, manifests)

    results = {
        "schema_version": RESULTS_SCHEMA_VERSION,
        "run_id": run_id,
        "name": cfg.name,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "duration_seconds": round(time.time() - started, 1),
        "harness": _harness_info(),
        "machine": describe_machine(cfg, next((c for c in configurations.values() if "start_error" not in c), None)),
        "benchmark": {"name": bench.name, "title": bench.title, "scale_factor": cfg.scale_factor,
                      "layout": ", ".join(cfg.layouts), "layouts": cfg.layouts},
        "dataset": _dataset_summary(manifests[cfg.layouts[0]]),
        "datasets": {lay: _dataset_summary(m) for lay, m in manifests.items()},
        "settings": {"warmup": cfg.warmup, "repetitions": cfg.repetitions, "rounds": cfg.rounds,
                     "timeout": cfg.timeout, "resources": cfg.resources, "cluster": cfg.cluster,
                     "queries": cfg.queries, "match": cfg.raw.get("match")},
        "run_config": cfg.raw,
        # commits of each target on top of the baseline, resolved when the request was validated
        "manifest": cfg.raw.get("manifest"),
        "configurations": list(configurations.values()),
        "queries": [r.as_dict() for r in records.values()],
    }
    if profile is not None:
        results["profile"] = profile
    if cfg.storage_delay:
        from . import storageproxy

        results["settings"]["storage"] = {**storage_settings(cfg), "proxy": storageproxy.IMAGE}
    if storage_requests is not None:
        results["storage_requests"] = storage_requests
    if telemetry:
        results["telemetry"] = telemetry
    if cfg.raw.get("annotations"):
        results["annotations"] = cfg.raw["annotations"]
    out = output_dir / run_id / "result.json"
    write_json(out, results)
    if profile is not None:
        from .profiling import write_markdown

        try:
            log.info("profile summary written to %s", write_markdown(results, out.parent))
        except Exception:  # noqa: BLE001 - profiling never fails the run
            log.error("profile summary failed:\n%s", traceback.format_exc())
    log.info("results written to %s", out)
    return out
